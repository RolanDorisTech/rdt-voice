import ast
import hashlib
import pathlib
import subprocess
import sys
import tempfile

root = pathlib.Path(__file__).resolve().parents[1]
patcher = root / "scripts/patch_desktop_backend.py"
sources = [
    ("canonical Voice", pathlib.Path.home() / "dev/rdt-voice/backend/server.py"),
    ("Connect Apple", root.parent / "backend/apple/server.py"),
]


def verify_privacy_contract(code, label):
    tree = ast.parse(code)
    compile(tree, label, "exec")
    functions = {
        node.name: node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "trans" in functions, f"{label}: trans() missing"
    trans = functions["trans"]

    caches = [
        node for node in ast.walk(trans)
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "cache_dir"
            for target in node.targets
        )
    ]
    assert len(caches) == 1, f"{label}: expected one cache_dir assignment"
    assert ast.unparse(caches[0].value) == (
        "None if benchmark_session else resolve_cache_dir_safe(audio_cache_dir)"
    ), f"{label}: benchmark still resolves/creates the recordings directory"

    parents = {
        child: parent
        for parent in ast.walk(trans)
        for child in ast.iter_child_nodes(parent)
    }
    copies = [
        node for node in ast.walk(trans)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "shutil"
        and node.func.attr == "copyfile"
        and len(node.args) >= 2
        and ast.unparse(node.args[1]) == "saved_path"
    ]
    assert len(copies) == 1, f"{label}: expected one ordinary recording-copy path"

    guarded = False
    ancestor = copies[0]
    while ancestor in parents:
        ancestor = parents[ancestor]
        if isinstance(ancestor, ast.If) and ast.unparse(ancestor.test) == "not benchmark_session":
            guarded = True
            break
    assert guarded, f"{label}: benchmark copy is not blocked by the lease guard"

    saved_values = [
        ast.unparse(value)
        for node in ast.walk(trans)
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict)
        for key, value in zip(node.value.keys, node.value.values)
        if isinstance(key, ast.Constant) and key.value == "saved_recording"
    ]
    assert saved_values and all(value == "bool(saved_path)" for value in saved_values), (
        f"{label}: response must report actual persistent save state"
    )
    assert "# RDT Connect benchmark no-save enforcement v1." in code
    assert "_rdt_require_benchmark_lease" in code
    assert "Benchmark requests must explicitly disable recording saves" in code
    assert "private_mode = True" in code
    assert "RDT-Benchmark-Session" in code
    assert '"inference_ms": round(_rdt_benchmark_inference_seconds * 1000.0, 3)' in code
    assert '"inference_provider": _rdt_benchmark_provider' in code
    assert '"inference_seconds": _rdt_benchmark_inference_seconds' in code


def run_source_case(label, source, temp):
    assert source.is_file(), f"{label} source is missing: {source}"
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    output = temp / (label.replace(" ", "-") + ".py")
    repeated = temp / (label.replace(" ", "-") + "-again.py")

    subprocess.run(
        [sys.executable, str(patcher), str(source), str(output)],
        check=True,
    )
    code = output.read_text(encoding="utf-8")
    verify_privacy_contract(code, label)

    subprocess.run(
        [sys.executable, str(patcher), str(output), str(repeated)],
        check=True,
    )
    assert output.read_bytes() == repeated.read_bytes(), (
        f"{label}: patcher is not idempotent"
    )
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before, (
        f"{label}: source input was modified"
    )
    print(f"PASS: {label} no-save, real response, parse/compile, idempotency, input isolation")


with tempfile.TemporaryDirectory(prefix="rdt-benchmark-no-save-dual-") as directory:
    temp = pathlib.Path(directory)
    for label, source in sources:
        run_source_case(label, source, temp)

print("PASS: both canonical Voice and Connect Apple transformations.")
