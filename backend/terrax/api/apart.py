"""Runs a request's heavy work outside the server's own process, so that it can neither slow nor crash the others."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException

from .. import isolate

log = logging.getLogger("terrax.api")

#: Longest time for a watershed or a validation sample, seconds.
WORK_S = 300


def apart(what: str, fn: Callable[..., Any], *args: Any, timeout_s: float = WORK_S, small: bool = False) -> Any:
    """fn(*args) in its own process, or for `small` work in a standing one. `what` names it when it does not finish."""
    try:
        return (isolate.pooled if small else isolate.maybe)(fn, *args, timeout_s=timeout_s)
    except isolate.Stopped as err:
        log.error("%s ended: %s", what, err)
        why = {"memory": "the server ran out of memory", "time": "it took too long"}.get(err.reason, "it crashed")
        raise HTTPException(503, f"The {what} could not be worked out: {why}. TerraX and other analyses are not affected.") from None
