"""The tools TerraX runs as jobs. Each takes (ctx, inputs, params) and returns a JSON-able result.

Each folder here is one tool, with the calculations that only it uses. It may import terrax.processing, common.py and
context.py, never another tool (tests/test_packages.py checks this).
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from collections.abc import Callable

from .context import ToolContext

Runner = Callable[[ToolContext, dict, dict], dict]
REGISTRY: dict[str, Runner] = {}
#: Tool packages that could not be loaded, with the error.
FAILED: dict[str, str] = {}
log = logging.getLogger("terrax.tools")


def tool(name: str):
    def deco(fn: Runner) -> Runner:
        REGISTRY[name] = fn
        return fn

    return deco


def load_all() -> dict[str, Runner]:
    """Imports every tool package in this folder, which registers its jobs. One that fails is logged and left out."""
    for m in pkgutil.iter_modules(__path__):
        if not m.ispkg or m.name in FAILED:
            continue
        try:
            importlib.import_module(f"{__name__}.{m.name}")
        except Exception as err:
            log.exception("The tool package “%s” could not be loaded; the other tools go on without it.", m.name)
            FAILED[m.name] = f"{type(err).__name__}: {err}"
            for job in [j for j, run in REGISTRY.items() if f"{run.__module__}.".startswith(f"{__name__}.{m.name}.")]:
                del REGISTRY[job]
    return REGISTRY
