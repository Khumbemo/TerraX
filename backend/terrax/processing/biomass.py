"""Root-to-shoot ratios (below-ground per above-ground biomass), used by Carbon & biomass and the CO₂ emissions of forest loss."""

from __future__ import annotations

from collections.abc import Callable
from typing import TypedDict


class RootShootZone(TypedDict):
    id: str
    label: str
    ratio: Callable[[float], float]  # root-to-shoot ratio for an AGB in t/ha
    rule: str


ROOT_SHOOT: list[RootShootZone] = [
    {"id": "trop-rain", "label": "Tropical rainforest", "ratio": lambda a: 0.37, "rule": "0.37"},
    {"id": "trop-moist", "label": "Tropical moist deciduous forest", "ratio": lambda a: 0.2 if a < 125 else 0.24, "rule": "0.20 if AGB < 125 t/ha, else 0.24"},
    {"id": "trop-dry", "label": "Tropical dry forest", "ratio": lambda a: 0.56 if a < 20 else 0.28, "rule": "0.56 if AGB < 20 t/ha, else 0.28"},
    {"id": "trop-shrub", "label": "Tropical shrubland", "ratio": lambda a: 0.4, "rule": "0.40"},
    {"id": "trop-mountain", "label": "Tropical mountain systems", "ratio": lambda a: 0.27, "rule": "0.27"},
    {"id": "temp-broadleaf", "label": "Temperate broadleaf forest", "ratio": lambda a: 0.46 if a < 75 else 0.23 if a <= 150 else 0.24, "rule": "0.46 if AGB < 75 t/ha, 0.23 for 75–150, 0.24 above"},
    {"id": "temp-conifer", "label": "Temperate conifer forest", "ratio": lambda a: 0.4 if a < 50 else 0.29 if a <= 150 else 0.2, "rule": "0.40 if AGB < 50 t/ha, 0.29 for 50–150, 0.20 above"},
]
