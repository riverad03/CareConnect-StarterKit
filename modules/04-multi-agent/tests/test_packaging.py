"""What goes into each deployable package (spec 04-evidence-investigation, task 5.1).
A Lambda package is a list of globs in Terraform. A module a handler imports but the list leaves out only fails when the function
first runs in AWS, so this reads the globs and follows every import (including the ones made lazily inside functions) from each
entry point. It also proves the investigator's package imports on its own, with no policy rules and no bridge.
"""
from __future__ import annotations
import ast
import importlib.util
import re
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
import pytest
MODULE = Path(__file__).resolve().parents[1]
SRC, LIB, INFRA = MODULE / "src", MODULE / "lib", MODULE / "infra"
LOCAL_ROOTS = {"investigation", "bridge", "agent", "careconnect_lib", "workflow_handlers", "review_handler", "investigator_main", "main"}
def tf_list(name: str) -> list[str]:
    text = (INFRA / "investigation.tf").read_text(encoding="utf-8")
    match = re.search(rf"^\s*{name}\s*=\s*\[(.*?)\]", text, re.M | re.S)
    assert match, f"{name} not found in infra/investigation.tf"
    return re.findall(r'"([^"]+)"', match.group(1))
def files_for(globs: list[str]) -> set[str]:
    return {p.relative_to(SRC).as_posix() for g in globs for p in SRC.glob(g) if p.is_file() and "__pycache__" not in p.parts}
def module_file(name: str, importer: str) -> list[str]:
    """The source files a dotted module name refers to (a package's __init__ and the module), or [] if it isn't ours."""
    if name.split(".")[0] not in LOCAL_ROOTS:
        return []
    base = name.replace(".", "/")
    found = []
    for root in (SRC, LIB):
        for candidate in (f"{base}.py", f"{base}/__init__.py"):
            if (root / candidate).is_file():
                found.append(candidate)
    return found
def closure(entry: str) -> set[str]:
    """Every local file reachable from an entry file by any import statement, lazy ones included."""
    seen, todo = set(), [entry]
    while todo:
        current = todo.pop()
        if current in seen:
            continue
        seen.add(current)
        path = (SRC if (SRC / current).is_file() else LIB) / current
        tree = ast.parse(path.read_text(encoding="utf-8"))
        package = current.rsplit("/", 1)[0].replace("/", ".") if "/" in current else ""
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    parts = package.split(".") if package else []
                    base = ".".join(parts[: len(parts) - (node.level - 1)] if node.level > 1 else parts)
                    module = f"{base}.{node.module}" if node.module else base
                else:
                    module = node.module or ""
                names = [module] + [f"{module}.{a.name}" for a in node.names]
            for name in names:
                for found in module_file(name, current):
                    todo.append(found)
    return seen
def covered(files: set[str], globs: list[str]) -> set[str]:
    """Files not in the package: src files are matched against the globs; lib and schemas ship whole."""
    in_package = files_for(globs)
    return {f for f in files if (SRC / f).is_file() and f not in in_package}
# ------------------------------------------------------------------ the five Lambda functions
@pytest.mark.parametrize("entry", ["workflow_handlers.py", "review_handler.py"])
def test_every_import_a_function_can_reach_is_in_its_package(entry):
    missing = covered(closure(entry), tf_list("investigation_source_globs"))
    assert missing == set(), f"{entry} can import files its package leaves out: {sorted(missing)}"
def test_the_bridges_version_2_route_has_everything_it_imports_lazily():
    package = files_for(["bridge/**/*.py"]) | files_for(tf_list("bridge_investigation_globs"))
    reachable = {f for f in closure("bridge/handler.py") if (SRC / f).is_file()}
    assert reachable - package == set(), f"the bridge can import files its package leaves out: {sorted(reachable - package)}"
def test_the_version_1_bridge_package_does_not_change_when_the_investigation_is_off():
    text = (INFRA / "bridge.tf").read_text(encoding="utf-8")
    assert "local.inv ? {" in text and "bridge_investigation_globs" in text and ": {}," in text      # the extra files are conditional
    assert "local.inv ? merge(local.investigation_env," in text and "INVESTIGATION_ENABLED = tostring(var.investigation_admit_new_requests)" in text                                       # so is the extra environment
def test_the_globs_ship_only_python_and_the_schemas_and_helpers():
    for name in ("investigation_source_globs", "bridge_investigation_globs"):
        assert all(g.endswith(".py") for g in tf_list(name)), name
# ------------------------------------------------------------------ the investigator's own package
def investigator_files() -> set[str]:
    shipped = {p.relative_to(SRC).as_posix() for p in (SRC / "investigation").rglob("*.py")}
    return shipped | {"investigator_main.py"}
def test_the_investigator_imports_nothing_outside_its_package():
    reachable = closure("investigator_main.py")
    outside = {f for f in reachable if (SRC / f).is_file()} - investigator_files()
    assert outside == set(), f"the investigator's package would be missing: {sorted(outside)}"
def test_the_investigators_package_has_no_policy_rules_and_no_bridge():
    reachable = closure("investigator_main.py")
    assert not any(f.startswith(("agent/", "bridge/")) for f in reachable)

def test_the_investigator_runs_from_a_folder_that_has_only_its_own_files():
    """Stage exactly what build_agent copies, with a stand-in for the AgentCore SDK, and import the entry point there."""
    spec = importlib.util.spec_from_file_location("build_agent", SRC / "build_agent.py")
    build_agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_agent)
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp)
        build_agent.add_investigator_sources(target)
        (target / "bedrock_agentcore").mkdir()
        (target / "bedrock_agentcore" / "__init__.py").write_text("")
        (target / "bedrock_agentcore" / "runtime.py").write_text(textwrap.dedent('''
            class BedrockAgentCoreApp:
                def entrypoint(self, fn): return fn
                def run(self): pass
        '''))
        code = "import main; assert callable(main.invoke); from investigation import runtime_app, loop, provenance, verifier"
        result = subprocess.run([sys.executable, "-c", code], cwd=target, capture_output=True, text=True,
                                env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(target), "PYTHONDONTWRITEBYTECODE": "1"})
        assert result.returncode == 0, result.stderr
        for forbidden in ("agent", "bridge"):
            assert not (target / forbidden).exists()
