"""Kontrak layer: tools tidak boleh bergantung pada agent; storage tidak ke tools."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
    return modules


def test_tools_do_not_import_agent_layer():
    for path in (ROOT / "tools").glob("*.py"):
        modules = _imports(path)
        assert not any(module == "agent" or module.startswith("agent.") for module in modules), (
            f"{path.name} mengimpor agent: {modules}"
        )


def test_storage_does_not_import_tools_layer():
    for path in (ROOT / "storage").glob("*.py"):
        modules = _imports(path)
        assert not any(module == "tools" or module.startswith("tools.") for module in modules), (
            f"{path.name} mengimpor tools: {modules}"
        )
