"""Architecture rules that import-linter can't express (03 §4.5; REV architecture item 2).

- Domain core is pure: no I/O, process, network, clock or randomness modules, and no ``open()``.
- Rule 6: only MOD-CAT contains Microsoft addresses (NFR-MAINT-05).
"""

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "m365linux"
DOMAIN = SRC / "domain"

IMPURE_MODULES = {
    "subprocess", "socket", "shutil", "pathlib", "time", "random", "secrets", "http", "urllib.request",
    "io", "tempfile", "fcntl", "resource", "signal", "threading", "asyncio", "logging", "sys",
}  # fmt: skip
MICROSOFT_HOST_RE = re.compile(
    r"(microsoftonline\.com|login\.microsoft\.com|sharepoint\.com|office\.com|cloud\.microsoft|"
    r"office365\.com|outlook\.com|teams\.microsoft\.com|live\.com|officeapps\.)",
    re.IGNORECASE,
)


def _modules(tree: ast.AST) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            out.add(node.module)
    return out


def test_domain_is_pure():
    problems = []
    for f in sorted(DOMAIN.glob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for mod in _modules(tree):
            if mod in IMPURE_MODULES or mod.split(".")[0] in IMPURE_MODULES - {"urllib"}:
                problems.append(f"{f.name}: imports {mod}")
            if mod == "os":
                problems.append(f"{f.name}: imports os (only os.path is pure)")
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in ("open", "print", "input")
            ):
                problems.append(f"{f.name}:{node.lineno}: calls {node.func.id}()")
    assert problems == []


def test_only_catalogue_contains_microsoft_addresses():
    offenders = []
    for f in sorted(SRC.rglob("*.py")):
        if f.name == "catalogue.py" and f.parent.name == "domain":
            continue
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and MICROSOFT_HOST_RE.search(node.value):
                # Docstrings are documentation, not configuration.
                offenders.append(f"{f.relative_to(SRC)}:{node.lineno}: {node.value[:60]!r}")
    docstring_lines = _docstring_lines()
    offenders = [o for o in offenders if o.split(":")[0] + ":" + o.split(":")[1] not in docstring_lines]
    assert offenders == []


def _docstring_lines() -> set[str]:
    out: set[str] = set()
    for f in SRC.rglob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                body = getattr(node, "body", [])
                if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                    out.add(f"{f.relative_to(SRC)}:{body[0].value.lineno}")
    return out


def test_every_message_call_passes_required_parameters():
    """Each ``message(MessageKey.X, …)`` call supplies the parameters its template needs (NFR-USE-01)."""
    import re as _re

    from m365linux.domain import msg

    needed = {k.name: set(_re.findall(r"\$\{?([a-z_]+)", " ".join(v[:4]))) for k, v in msg._T.items()}
    problems = []
    for f in sorted(SRC.rglob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "message"):
                continue
            if not node.args or not isinstance(node.args[0], ast.Attribute):
                continue  # dynamic key (e.g. startup._fail) — covered by unit tests
            key = node.args[0].attr
            given = {kw.arg for kw in node.keywords if kw.arg}
            if any(kw.arg is None for kw in node.keywords):
                continue  # **params
            missing = needed.get(key, set()) - given
            if missing:
                problems.append(f"{f.relative_to(SRC)}:{node.lineno}: {key} missing {sorted(missing)}")
    assert problems == []


def test_no_python_event_filters():
    """A Python event filter on the application crashes PySide6 6.12 once a web view exists (D-090)."""
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "src" / "m365linux"
    offenders = [p.name for p in src.rglob("*.py") if "installEventFilter(" in p.read_text(encoding="utf-8")]
    assert offenders == []
