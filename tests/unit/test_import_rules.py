"""PROMPT §7: M1·M2·M3 사이의 직접 import 금지. core/collectors를 통해서만 연결."""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "lawscope"
FEATURES = ("bills", "history", "foreign")


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level:  # 상대 import: 패키지 기준으로 해석
                parts = path.relative_to(SRC).parts[:-1]
                base = list(parts[: len(parts) - (node.level - 1)]) if node.level > 1 else list(parts)
                mod = ".".join(["lawscope", *base, *([mod] if mod else [])])
            names.add(mod)
    return names


def test_feature_modules_do_not_import_each_other():
    violations = []
    for feat in FEATURES:
        for py in (SRC / feat).rglob("*.py"):
            for name in _imports(py):
                for other in FEATURES:
                    if other != feat and (name == f"lawscope.{other}" or name.startswith(f"lawscope.{other}.")):
                        violations.append(f"{py.relative_to(SRC)} -> {name}")
    assert not violations, violations


def test_core_does_not_import_feature_modules():
    violations = []
    for py in (SRC / "core").rglob("*.py"):
        for name in _imports(py):
            if any(name == f"lawscope.{f}" or name.startswith(f"lawscope.{f}.") for f in FEATURES):
                violations.append(f"{py.relative_to(SRC)} -> {name}")
    assert not violations, violations
