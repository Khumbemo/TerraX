"""Each tool is a package of its own: no import crosses to another tool, and one that is broken leaves the rest working."""

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "terrax"
SHARED = {"common", "context"}  # terrax/tools/common.py and context.py, for every tool


def _imports(path: Path) -> set[str]:
    """Full names of everything a file imports from terrax, also inside functions."""
    package = ("terrax", *path.relative_to(ROOT).parent.parts)
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = [*package[: len(package) - node.level + 1]] if node.level else []
            base += node.module.split(".") if node.module else []
            out |= {".".join([*base, a.name]) for a in node.names}
    return {m for m in out if m.startswith("terrax.")}


def _tool(module: str) -> str | None:
    """The tool a module belongs to: terrax.tools.water.waterbodies → water."""
    parts = module.split(".")
    return parts[2] if parts[1] == "tools" and len(parts) > 2 and (ROOT / "tools" / parts[2]).is_dir() else None


def crossings() -> list[str]:
    out = []
    for area in ("processing", "tools"):
        for path in sorted((ROOT / area).rglob("*.py")):
            rel = path.relative_to(ROOT)
            own = rel.parts[1] if area == "tools" and len(rel.parts) > 2 else None
            if rel == Path("tools/__init__.py"):
                continue
            for m in sorted(_imports(path)):
                other = _tool(m)
                if m.startswith("terrax.api") or (area == "processing" and m.startswith("terrax.tools")) or (other and other != own):
                    out.append(f"{rel} → {m}")
    return out


def test_no_import_crosses_a_boundary():
    assert crossings() == []


def test_every_tool_is_a_package_and_loads():
    from terrax import tools

    tools.load_all()
    assert tools.FAILED == {}
    assert {p.stem for p in (ROOT / "tools").glob("*.py")} == {"__init__", *SHARED}


def test_a_broken_tool_leaves_the_others(tmp_path, monkeypatch, caplog):
    from terrax import tools

    (tmp_path / "broken_tool").mkdir()
    (tmp_path / "broken_tool" / "__init__.py").write_text(
        "from terrax.tools import tool\n\n\n@tool('half_loaded')\ndef run(ctx, inputs, params):\n    return {}\n\n\nraise RuntimeError('no such library')\n")
    monkeypatch.setattr(tools, "__path__", [*tools.__path__, str(tmp_path)])
    monkeypatch.setattr(tools, "FAILED", {})
    loaded = tools.load_all()
    assert {"forest", "water", "terrain"} <= set(loaded)
    assert "half_loaded" not in loaded  # it failed after registering its job
    assert "no such library" in tools.FAILED["broken_tool"]
    assert "broken_tool" in caplog.text and "Traceback" in caplog.text
    sys.modules.pop("terrax.tools.broken_tool", None)
