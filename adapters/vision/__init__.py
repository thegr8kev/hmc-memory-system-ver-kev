"""Single-camera vision observations mapped onto A0 v0.2 events."""

from .adapter import IngestedObservation, VisionEventAdapter
from .mapping import MappingError, map_observation
from .query import describe_answer, locate, render_answer
from .synthetic import DEFAULT_SCENARIO, load_scenario

__all__ = [
    "DEFAULT_SCENARIO",
    "IngestedObservation",
    "MappingError",
    "VisionEventAdapter",
    "describe_answer",
    "load_scenario",
    "locate",
    "map_observation",
    "render_answer",
]
