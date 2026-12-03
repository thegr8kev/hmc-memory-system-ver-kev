"""Plug-and-play bridge for Manuscript-chen/home-memory-companion."""

from .bridge import (
    ALLOWED_REMOVAL_BASES,
    HMC_VISUAL_ACTIONS,
    HmcBridgeAdapter,
    HmcBridgeError,
    render_spoken_answer,
)
from .evidence import normalize_hmc_timestamp, validate_evidence_path
from .vocab import (
    CANONICAL_TO_HMC_OBJECT,
    DEFAULT_OBJECT_LABELS,
    DEFAULT_SLOT_LABELS,
    HMC_TO_CANONICAL_OBJECT,
    AliasRegistry,
    SlotValidator,
    object_label,
    slot_label,
    to_canonical_object_id,
    to_hmc_object_id,
)

__all__ = [
    "ALLOWED_REMOVAL_BASES",
    "CANONICAL_TO_HMC_OBJECT",
    "DEFAULT_OBJECT_LABELS",
    "DEFAULT_SLOT_LABELS",
    "HMC_TO_CANONICAL_OBJECT",
    "HMC_VISUAL_ACTIONS",
    "AliasRegistry",
    "HmcBridgeAdapter",
    "HmcBridgeError",
    "SlotValidator",
    "normalize_hmc_timestamp",
    "object_label",
    "render_spoken_answer",
    "slot_label",
    "to_canonical_object_id",
    "to_hmc_object_id",
    "validate_evidence_path",
]
