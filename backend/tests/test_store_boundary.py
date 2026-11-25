import ast
from pathlib import Path
import re

# --- CONTRACT CONSTANTS ---

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
FORBIDDEN_MODULES = ("store.connection", "store.recovery", "store.source", "store.write")
SQL_PATTERN = re.compile(
    r"(select\s+.+\s+from\s+|insert\s+into\s+|update\s+\w+\s+set\s+|delete\s+from\s+|\.cursor\()",
    re.IGNORECASE,
)


# --- BOUNDARY CHECKERS ---

# Function to inspect one source file's AST imports for forbidden internal store modules
def _find_forbidden_imports(path: Path, text: str) -> list[str]:
    violations: list[str] = []
    rel = path.relative_to(SRC_ROOT).as_posix()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                for forbidden in FORBIDDEN_MODULES:
                    if alias.name == forbidden or alias.name.startswith(forbidden + "."):
                        violations.append(f"{rel}:{node.lineno}: forbidden import {alias.name}")
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                full = f"{node.module}.{alias.name}"
                for forbidden in FORBIDDEN_MODULES:
                    matched_module = node.module == forbidden or node.module.startswith(forbidden + ".")
                    matched_member = full == forbidden
                    if matched_module or matched_member:
                        violations.append(f"{rel}:{node.lineno}: forbidden import from {node.module} ({alias.name})")
    return violations


# Function to scan non-store files for raw SQL or cursor calls, because etl_trace owns only the SQL proxy
def _find_sql_leaks(path: Path, text: str) -> list[str]:
    rel = path.relative_to(SRC_ROOT).as_posix()
    if rel == "etl_trace.py":
        return []
    leaks: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if SQL_PATTERN.search(line):
            leaks.append(f"{rel}:{lineno}: SQL/cursor leak outside store/: {line.strip()}")
    return leaks


# --- TESTS ---

# Function to verify all production files outside store/ honor the domain-submodule boundary
def test_store_boundary_has_no_forbidden_imports_or_sql_leaks() -> None:
    errors: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts or "store" in path.parts:
            continue
        text = path.read_text(encoding="utf-8-sig")
        errors.extend(_find_forbidden_imports(path, text))
        errors.extend(_find_sql_leaks(path, text))

    assert not errors, "\n".join(errors)
