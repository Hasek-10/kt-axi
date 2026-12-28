"""Export compiler locations from real TT-MLIR lowering with mock targets."""
import hashlib
import json
from forge import ir, passes, cases, source
from kt_axi.api import lowering


def walk(op):
    yield op
    for region in op.regions:
        for block in region.blocks:
            for child in block.operations:
                yield from walk(child.operation)


def compile_case(text, arch):
    with ir.Context() as ctx:
        ctx.enable_multithreading(False)
        module = ir.Module.parse(text)
        before = [
            dict(location=str(o.location), forge_op=o.name)
            for o in walk(module.operation)
            if o.name.startswith("ttir.")
        ]
        passes.ttir_to_ttnn_backend_pipeline(module, "mock-system-desc-arch=" + arch)
        if not module.operation.verify():
            raise ValueError("invalid IR")
        artifact = hashlib.sha256(
            (
                arch
                + "\n"
                + text
                + "\n"
                + module.operation.get_asm(enable_debug_info=True)
            ).encode()
        ).hexdigest()
        after = [
            dict(locations=[str(o.location)], op_id=str(i), ttnn_op=o.name)
            for i, o in enumerate(walk(module.operation))
            if o.name.startswith("ttnn.") and o.name != "ttnn.deallocate"
        ]
        return lowering(before, after, artifact)


if __name__ == "__main__":
    for name, m, n, arch in cases:
        for r in compile_case(source(name, m, n), arch):
            print(json.dumps(r, separators=(",", ":")))
