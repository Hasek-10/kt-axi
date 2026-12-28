"""Buffered opt-in runtime instrumentation. The runner supplies dispatch identities."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
from pathlib import Path
from threading import Lock
from time import perf_counter_ns
from .provenance import ident


class DispatchRecorder:
    def __init__(self, run, runtime, compiler):
        self.run = ident(dict(run=run), "run")
        self.runtime = ident(dict(runtime=runtime), "runtime")
        self.operations = {}
        for r in compiler:
            key = ident(r, "artifact"), ident(r, "op_id")
            if key in self.operations:
                raise ValueError("duplicate operation")
            self.operations[key] = ident(r, "ttnn_op")
        self.active = ContextVar("active_operation", default=None)
        self.lock = Lock()
        self.records = {}
        self.pending = 0
        self.failed = False
        self.sealed = False

    @contextmanager
    def operation(self, artifact, op_id, ttnn_op):
        key = artifact, op_id
        if key not in self.operations or self.operations[key] != ttnn_op:
            raise ValueError("unexpected operation")
        with self.lock:
            if self.sealed:
                raise ValueError("capture closed")
            self.pending += 1
        batch = []
        ctx = self.active.set((key, batch))
        start = perf_counter_ns()
        try:
            yield self.dispatch
            end = perf_counter_ns()
            with self.lock:
                if not batch:
                    raise ValueError("no dispatch observed")
                for row in batch:
                    row.update(host_start_ns=start, host_end_ns=end)
        except BaseException:
            with self.lock:
                self.failed = True
            raise
        finally:
            self.active.reset(ctx)
            with self.lock:
                self.pending -= 1

    def dispatch(self, *, chip, host_id, trace_id=None, replay_id=None):
        active = self.active.get()
        if active is None:
            raise ValueError("dispatch outside operation")
        (artifact, op), batch = active

        def label(v):
            if type(v) not in (str, int) or not str(v).strip():
                raise ValueError("invalid dispatch id")
            return str(v)

        key = (
            label(chip),
            label(host_id),
            label(trace_id) if trace_id is not None else "-",
            label(replay_id) if replay_id is not None else "-",
        )
        with self.lock:
            if key in self.records:
                raise ValueError("duplicate dispatch")
            row = dict(
                run=self.run,
                runtime=self.runtime,
                artifact=artifact,
                op_id=op,
                ttnn_op=self.operations[artifact, op],
                chip=key[0],
                host_id=key[1],
                trace_id=key[2],
                replay_id=key[3],
                submit_ns=perf_counter_ns(),
            )
            self.records[key] = row
            batch.append(row)

    def export(self, path):
        with self.lock:
            if self.failed or self.pending or self.sealed or not self.records:
                raise ValueError("incomplete or closed capture")
            if {
                (r["artifact"], r["op_id"]) for r in self.records.values()
            } != self.operations.keys():
                raise ValueError("missing operations")
            with Path(path).open("x") as out:
                for r in self.records.values():
                    print(json.dumps(r, separators=(",", ":")), file=out)
            self.sealed = True
            return len(self.records)

    @contextmanager
    def ttnn_hooks(self, decorators, resolve):
        """Attach to a dedicated TT-NN worker. resolve returns artifact, op ID or None.
        The worker's Metal launch callback calls self.dispatch inside its operation.
        """
        from contextlib import ExitStack
        from threading import get_ident

        owner = get_ident()
        stack = []

        def before(op, args, kwargs):
            if get_ident() != owner:
                raise ValueError("TT-NN hook requires a dedicated worker")
            ids = resolve(op, args, kwargs)
            if ids is None:
                if stack and stack[-1][1] is not None:
                    raise ValueError("unmapped nested operation")
                stack.append((op, None))
                return
            cm = self.operation(*ids, op.python_fully_qualified_name)
            cm.__enter__()
            stack.append((op, cm))

        def after(op, args, kwargs, output):
            if not stack or stack[-1][0] is not op:
                raise ValueError("unbalanced TT-NN hooks")
            _, cm = stack.pop()
            if cm:
                cm.__exit__(None, None, None)

        # Some TT-NN versions pop their hooks only on normal context exit.
        hooks = ExitStack()
        try:
            hooks.enter_context(decorators.register_pre_operation_hook(before))
            hooks.enter_context(decorators.register_post_operation_hook(after))
            yield self.dispatch
            if stack:
                raise ValueError("missing TT-NN completion")
        except BaseException:
            self.failed = True
            raise
        finally:
            hooks.close()
            while stack:
                _, cm = stack.pop()
                if cm:
                    cm.__exit__(RuntimeError, RuntimeError("incomplete dispatch"), None)
