"""Map raw single-camera observations onto A0 v0.2 events.

Mapping rules (A0 v0.2 contract §1-§2)
======================================

Observation kind -> (event_type, source_type)::

    visible            -> first_seen          (visual)
    visible+event_type -> placed              (visual)   # optional override
    occluded           -> occluded            (visual)
    absent             -> removed             (visual)
    user_report        -> placed | reported   (user_report)
    device_unavailable -> device_unavailable  (system)

Time semantics are the load-bearing part of this mapping:

* ``recorded_at`` is the moment the observation entered the system and is
  always copied verbatim (required by A0).
* ``occurred_at`` is copied *only* from the observation. A verbal report such
  as "I put the key in the drawer" may be recorded at 09:00 without knowing
  when it actually happened, so the mapped event carries
  ``occurred_at = None``. ``recorded_at`` is never used as a stand-in for
  ``occurred_at``.

Required fields per event type follow the engine's own validation:
``object_id`` is required for every observation/report, ``location_id`` is
required for the positive claims ``first_seen``/``placed``/``reported``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class MappingError(ValueError):
    """An observation cannot be expressed as an A0 v0.2 event."""


# kind -> (default event_type, allowed event_types, source_type)
KIND_RULES = {
    "visible": ("first_seen", ("first_seen", "placed"), "visual"),
    "occluded": ("occluded", ("occluded",), "visual"),
    "absent": ("removed", ("removed",), "visual"),
    "user_report": ("placed", ("placed", "reported"), "user_report"),
    "device_unavailable": ("device_unavailable", ("device_unavailable",), "system"),
}

# event types whose A0 semantics assert a positive location.
LOCATION_REQUIRED = frozenset({"first_seen", "placed", "reported"})

# Every event except a device outage identifies the object being observed.
OBJECT_OPTIONAL = frozenset({"device_unavailable"})

# Permitted bases for mapping an ``absent`` observation to ``removed``.
ALLOWED_REMOVAL_BASES = frozenset({
    "action_verified",
    "hand_interaction",
    "departure_track",
    "confirmed_transfer",
})


def _text(observation: Mapping[str, Any], field: str, *, nullable: bool = False):
    value = observation.get(field)
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not value.strip():
        raise MappingError(f"{field} must be a non-empty string")
    return value


def map_observation(observation: Mapping[str, Any]) -> dict:
    """Return a complete A0 v0.2 event dict for one observation.

    The caller supplies scope (``household_id``/``user_id``) and
    ``scenario_id`` on the observation; ``VisionEventAdapter`` injects them
    from its configuration so sample files can stay scope-free.
    """
    if not isinstance(observation, Mapping):
        raise MappingError("observation must be a mapping")
    obs = dict(observation)

    kind = obs.get("kind")
    if kind not in KIND_RULES:
        raise MappingError(
            f"kind must be one of {sorted(KIND_RULES)}, got {kind!r}"
        )
    default_type, allowed_types, source_type = KIND_RULES[kind]
    event_type = obs.get("event_type") or default_type
    if event_type not in allowed_types:
        raise MappingError(
            f"kind {kind!r} cannot produce event_type {event_type!r}; "
            f"allowed: {list(allowed_types)}"
        )

    recorded_at = _text(obs, "recorded_at")
    occurred_at = obs.get("occurred_at")
    if occurred_at == "":
        raise MappingError("occurred_at must be null or an ISO 8601 timestamp")
    # Never substitute recorded_at for a missing occurrence time (A0 §1).

    object_id = obs.get("object_id")
    if event_type not in OBJECT_OPTIONAL or object_id is not None:
        object_id = _text(obs, "object_id")
    else:
        object_id = None

    location_id = obs.get("location_id")
    if location_id is not None:
        location_id = _text(obs, "location_id")
    if event_type in LOCATION_REQUIRED and location_id is None:
        raise MappingError(f"location_id is required for {event_type}")

    if kind == "absent":
        if obs.get("missed_detection") is True:
            raise MappingError("missed_detection cannot be mapped to removed")
        removal_basis = obs.get("removal_basis")
        if removal_basis is not None:
            if not isinstance(removal_basis, str) or removal_basis not in ALLOWED_REMOVAL_BASES:
                raise MappingError(
                    f"removal_basis must be one of {sorted(ALLOWED_REMOVAL_BASES)}, "
                    f"got {removal_basis!r}"
                )
        evidence_ref = _text(obs, "evidence_ref")
    else:
        evidence_ref = _text(obs, "evidence_ref", nullable=True)

    return {
        "schema_version": "0.1",
        "scenario_id": _text(obs, "scenario_id"),
        "household_id": _text(obs, "household_id"),
        "user_id": _text(obs, "user_id"),
        "event_id": _text(obs, "observation_id"),
        "event_type": event_type,
        "source_type": source_type,
        "object_id": object_id,
        "location_id": location_id,
        "occurred_at": occurred_at,
        "recorded_at": recorded_at,
        "evidence_ref": evidence_ref,
        "supersedes": None,
        "correction": None,
    }
