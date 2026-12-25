"""Measure TTIR lowering using mock architectures in the Forge TT-MLIR compiler."""
import random
import re
import statistics as st
import time

from ttmlir import ir, passes

from metrics import stats, write


def source(name, m, n):
    t = f"tensor<{m}x{n}xbf16>"
    args = [t]
    steps = []

    def append(op, ids, attrs="", out=t):
        x = len(steps)
        types = ",".join(args[int(i)] if i.isdigit() else t for i in ids)
        operands = ",".join("%" + i for i in ids)
        steps.append(f'%v{x} = "ttir.{op}"({operands}) {attrs} : ({types})->{out}')
        return f"v{x}"

    out = t
    if name == "transpose":
        out = f"tensor<{n}x{m}xbf16>"
        append(name, ["0"], "{dim0=0:si32,dim1=1:si32}", out)
    elif name in ["matmul", "mlp", "attention"]:
        args.append(f"tensor<{n}x{n}xbf16>")
        v = append("matmul", ["0", "1"])
        if name == "mlp":
            args.append(t)
            for _ in range(3):
                v = append("add", [v, "2"])
                v = append("silu", [v])
                v = append("matmul", [v, "1"])
        if name == "attention":
            v = append("softmax", [v], "{dimension=1:si32}")
            append("matmul", [v, "1"])
    elif name in ["add", "multiply", "subtract"]:
        args.append(t)
        append(name, ["0", "1"])
    elif name == "softmax":
        append(name, ["0"], "{dimension=1:si32}")
    else:
        append(name, ["0"])
    return (
        "module {func.func @main("
        + ",".join("%" + str(i) + ": " + s for i, s in enumerate(args))
        + ")->"
        + out
        + " {"
        + "\n".join(steps)
        + f" return %v{len(steps)-1} : "
        + out
        + "}}"
    )


def run(case):
    name, m, n, arch = case
    text = source(name, m, n)
    with ir.Context() as ctx:
        ctx.enable_multithreading(False)
        t = time.perf_counter_ns()
        mod = ir.Module.parse(text)
        p = time.perf_counter_ns()
        passes.ttir_to_ttnn_backend_pipeline(mod, "mock-system-desc-arch=" + arch)
        e = time.perf_counter_ns()
        if not mod.operation.verify():
            raise ValueError("verification failed")
        out = str(mod)
        if not (
            "arch = <" + arch + ">" in out and "ttnn." in out and '"ttir.' not in out
        ):
            raise ValueError("unexpected target or IR")
        ops = re.findall(r'"ttnn\.([\w]+)"', out)
        return (p - t) / 1000, (e - p) / 1000, ops


cases = [
    (op, m, n, a)
    for op in "add multiply subtract matmul relu gelu silu sigmoid tanh exp rsqrt softmax transpose attention mlp".split()
    for m, n in [(1, 4096), (128, 128), (512, 512)]
    for a in ["blackhole", "wormhole_b0"]
]


def main():
    rng = random.Random(42)
    times = {k: [] for k in cases}
    for j in range(36):
        rng.shuffle(cases)
        for case in cases:
            result = run(case)
            if j >= 5:
                times[case].append(result)
    rows = []
    for (op, m, n, a), v in times.items():
        names = [z for z in v[-1][2] if z != "deallocate"]
        expected = dict(
            transpose=["permute"],
            attention=["matmul", "softmax", "matmul"],
            mlp=["matmul"] + ["add", "silu", "matmul"] * 3,
        ).get(op, [op])
        if names != expected:
            raise ValueError(f"unexpected lowering for {op}: {names}")
        rows.append(
            dict(
                operation=op,
                target=a,
                shape=f"{m}×{n}",
                **stats([t[1] / 1000 for t in v]),
                parse_us=round(st.median(t[0] for t in v), 3),
                emitted=" → ".join(names),
            )
        )
    write(rows)


if __name__ == "__main__":
    main()
