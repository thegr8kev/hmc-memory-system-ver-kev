"""Bridge adapter between home-memory-companion (HMC) and A0/A1 MemoryEngine."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from memory_engine import records as engine_records

from .evidence import normalize_hmc_timestamp, validate_evidence_path
from .vocab import (
    AliasRegistry,
    SlotValidator,
    object_label,
    slot_label,
    to_canonical_object_id,
)


ALLOWED_REMOVAL_BASES = frozenset({
    "departure_track",
    "hand_interaction",
    "action_verified",
    "confirmed_transfer",
})

HMC_VISUAL_ACTIONS = frozenset({
    "first_seen",
    "placed",
    "removed",
    "occluded",
    "unseparated",
    "device_unavailable",
})

LOCATION_OPTIONAL_ACTIONS = frozenset({
    "removed",
    "occluded",
    "unseparated",
    "device_unavailable",
})

_SECURITY_REJECTION_REASONS = frozenset({
    "invalid_path",
    "unc_path",
    "absolute_path",
    "path_traversal",
    "outside_repo_root",
    "outside_allowed_roots",
})


class HmcBridgeError(ValueError):
    """Raised when an HMC input violates contract or safety gates."""


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HmcBridgeError(f"{field} must be a non-empty string")
    return value.strip()


def _format_spoken_time(ts_str: str | None) -> str | None:
    if not ts_str:
        return None
    try:
        iso = ts_str[:-1] + "+00:00" if ts_str.endswith("Z") else ts_str
        parsed = datetime.fromisoformat(iso)
        return parsed.strftime("%H:%M")
    except ValueError:
        return None


class HmcBridgeAdapter:
    """Adapt HMC state-machine outputs and confirmed speech into A0/A1 events."""

    def __init__(
        self,
        engine,
        scope: Mapping[str, Any],
        *,
        scenario_id: str = "HMC-BRIDGE",
        allowed_slots: Iterable[str] | None = None,
        repo_root: Path | str | None = None,
        allowed_evidence_roots: Sequence[Path | str] | None = None,
        check_evidence_exists: bool = False,
        alias_registry: AliasRegistry | None = None,
    ):
        if not isinstance(scope, Mapping):
            raise HmcBridgeError("scope must be a mapping")
        household_id = _require_text(scope.get("household_id"), "scope.household_id")
        user_id = _require_text(scope.get("user_id"), "scope.user_id")
        self.scope = {"household_id": household_id, "user_id": user_id}
        self.scenario_id = _require_text(scenario_id, "scenario_id")
        self.engine = engine
        self.slot_validator = SlotValidator(allowed_slots)
        self.repo_root = Path(repo_root) if repo_root is not None else Path.cwd()
        self.allowed_evidence_roots = (
            [Path(root) for root in allowed_evidence_roots]
            if allowed_evidence_roots is not None
            else None
        )
        self.check_evidence_exists = bool(check_evidence_exists)
        self.alias_registry = alias_registry if alias_registry is not None else AliasRegistry()
        self.evidence_metadata: dict[str, dict[str, Any]] = {}
        self.rejected_speech_log: list[dict[str, Any]] = []

    @staticmethod
    def engine_supports_unseparated() -> bool:
        """Return whether the underlying MemoryEngine accepts 'unseparated'."""
        return "unseparated" in getattr(engine_records, "EVENT_SOURCES", {})

    def _resolve_object_id(self, cls: str | None, *, required: bool) -> str | None:
        if cls is None:
            if required:
                raise HmcBridgeError("cls is required for this action")
            return None
        cleaned = _require_text(cls, "cls")
        resolved = self.alias_registry.resolve(cleaned)
        if resolved is not None:
            return resolved
        return to_canonical_object_id(cleaned)

    def _validate_evidence(
        self,
        evidence_path: str | None,
        *,
        required: bool,
    ) -> tuple[str | None, str]:
        if evidence_path is None:
            if required:
                raise HmcBridgeError("evidence_path is required for removed action")
            return None, "empty"

        normalized, status = validate_evidence_path(
            evidence_path,
            repo_root=self.repo_root,
            allowed_roots=self.allowed_evidence_roots,
            must_exist=self.check_evidence_exists,
        )
        if status in _SECURITY_REJECTION_REASONS:
            raise HmcBridgeError(f"unsafe evidence_path rejected ({status}): {evidence_path!r}")
        if status == "missing_file":
            if required:
                raise HmcBridgeError(f"evidence file missing on disk: {evidence_path!r}")
            return None, "missing_file"
        if status != "ok":
            if required:
                raise HmcBridgeError(f"invalid evidence_path ({status}): {evidence_path!r}")
            return None, status
        return normalized, "ok"

    def _build_visual_event_and_meta(
        self,
        *,
        event_id: str,
        cls: str | None,
        action: str,
        slot_id: str | None = None,
        ts: str | None = None,
        recorded_at: str | None = None,
        instance_id: int | None = None,
        evidence_path: str | None = None,
        bbox: Sequence[float] | None = None,
        score: float | None = None,
        track_id: str | int | None = None,
        removal_basis: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        event_id_clean = _require_text(event_id, "event_id")
        action_clean = _require_text(action, "action")
        if action_clean not in HMC_VISUAL_ACTIONS:
            raise HmcBridgeError(
                f"action must be one of {sorted(HMC_VISUAL_ACTIONS)}, got {action!r}"
            )

        object_id = self._resolve_object_id(
            cls, required=(action_clean != "device_unavailable")
        )
        try:
            validated_slot = self.slot_validator.validate(
                slot_id, required=(action_clean not in LOCATION_OPTIONAL_ACTIONS)
            )
        except ValueError as exc:
            raise HmcBridgeError(str(exc)) from exc

        try:
            occurred_at_norm = normalize_hmc_timestamp(ts)
            recorded_at_norm = (
                normalize_hmc_timestamp(recorded_at)
                if recorded_at is not None
                else occurred_at_norm
            )
        except ValueError as exc:
            raise HmcBridgeError(str(exc)) from exc

        if recorded_at_norm is None:
            raise HmcBridgeError("recorded_at or ts must be provided")

        if action_clean == "removed":
            if (
                not isinstance(removal_basis, str)
                or removal_basis not in ALLOWED_REMOVAL_BASES
            ):
                raise HmcBridgeError(
                    f"removed action requires removal_basis in {sorted(ALLOWED_REMOVAL_BASES)}, "
                    f"got {removal_basis!r}"
                )

        evidence_ref, evidence_status = self._validate_evidence(
            evidence_path, required=(action_clean == "removed")
        )

        source_type = "system" if action_clean == "device_unavailable" else "visual"
        event: dict[str, Any] = {
            "schema_version": "0.1",
            "scenario_id": self.scenario_id,
            "household_id": self.scope["household_id"],
            "user_id": self.scope["user_id"],
            "event_id": event_id_clean,
            "event_type": action_clean,
            "source_type": source_type,
            "object_id": object_id,
            "location_id": validated_slot,
            "occurred_at": occurred_at_norm,
            "recorded_at": recorded_at_norm,
            "evidence_ref": evidence_ref,
            "supersedes": None,
            "correction": None,
        }
        if instance_id is not None:
            event["instance_id"] = instance_id

        meta = {
            "event_id": event_id_clean,
            "raw_cls": cls,
            "canonical_object_id": object_id,
            "hmc_action": action_clean,
            "instance_id": 1 if instance_id is None else instance_id,
            "bbox": list(bbox) if bbox is not None else None,
            "score": score,
            "track_id": track_id,
            "removal_basis": removal_basis,
            "evidence_path": evidence_ref,
            "evidence_status": evidence_status,
        }
        return event, meta

    def to_a0_event(
        self,
        *,
        event_id: str,
        cls: str | None,
        action: str,
        slot_id: str | None = None,
        ts: str | None = None,
        recorded_at: str | None = None,
        instance_id: int | None = None,
        evidence_path: str | None = None,
        bbox: Sequence[float] | None = None,
        score: float | None = None,
        track_id: str | int | None = None,
        removal_basis: str | None = None,
    ) -> dict[str, Any]:
        """Map an HMC visual/system state-machine event to an A0 event dict."""
        event, _ = self._build_visual_event_and_meta(
            event_id=event_id,
            cls=cls,
            action=action,
            slot_id=slot_id,
            ts=ts,
            recorded_at=recorded_at,
            instance_id=instance_id,
            evidence_path=evidence_path,
            bbox=bbox,
            score=score,
            track_id=track_id,
            removal_basis=removal_basis,
        )
        return event

    def ingest_visual(
        self,
        *,
        event_id: str,
        cls: str | None,
        action: str,
        slot_id: str | None = None,
        ts: str | None = None,
        recorded_at: str | None = None,
        instance_id: int | None = None,
        evidence_path: str | None = None,
        bbox: Sequence[float] | None = None,
        score: float | None = None,
        track_id: str | int | None = None,
        removal_basis: str | None = None,
        expected_epoch: int | None = None,
    ) -> dict[str, Any]:
        """Map and ingest an HMC visual/system event, storing sidecar metadata."""
        event, meta = self._build_visual_event_and_meta(
            event_id=event_id,
            cls=cls,
            action=action,
            slot_id=slot_id,
            ts=ts,
            recorded_at=recorded_at,
            instance_id=instance_id,
            evidence_path=evidence_path,
            bbox=bbox,
            score=score,
            track_id=track_id,
            removal_basis=removal_basis,
        )

        if event["event_type"] == "unseparated" and not self.engine_supports_unseparated():
            self.evidence_metadata[event["event_id"]] = meta
            return {
                "ingested": False,
                "reason": "engine_unsupported_event_type",
                "event": event,
                "receipt": None,
                "evidence_metadata": dict(meta),
            }

        if expected_epoch is not None:
            receipt = self.engine.ingest(
                self.scope, event, expected_epoch=expected_epoch
            )
        else:
            receipt = self.engine.ingest(self.scope, event)
        self.evidence_metadata[event["event_id"]] = meta
        return {
            "ingested": True,
            "event": event,
            "receipt": receipt,
            "evidence_metadata": dict(meta),
        }

    def ingest_confirmed_speech(
        self,
        *,
        event_id: str,
        cls: str,
        slot_id: str,
        agreed: bool,
        recorded_at: str,
        occurred_at: str | None = None,
        event_type: str = "reported",
        evidence_path: str | None = None,
        instance_id: int | None = None,
        raw_utterance: str | None = None,
        is_medication_intake: bool = False,
        self_report: bool = True,
        expected_epoch: int | None = None,
    ) -> dict[str, Any]:
        """Ingest a user speech report only after explicit readback confirmation."""
        event_id_clean = _require_text(event_id, "event_id")
        if agreed is not True:
            rejection = {
                "event_id": event_id_clean,
                "cls": cls,
                "slot_id": slot_id,
                "recorded_at": recorded_at,
                "raw_utterance": raw_utterance,
                "reason": "not_confirmed",
            }
            self.rejected_speech_log.append(rejection)
            return {"ingested": False, "reason": "not_confirmed"}

        if is_medication_intake and self_report is not True:
            rejection = {
                "event_id": event_id_clean,
                "cls": cls,
                "slot_id": slot_id,
                "recorded_at": recorded_at,
                "raw_utterance": raw_utterance,
                "reason": "medication_requires_self_report",
            }
            self.rejected_speech_log.append(rejection)
            return {"ingested": False, "reason": "medication_requires_self_report"}

        if event_type not in {"reported", "placed"}:
            raise HmcBridgeError(
                f"confirmed speech event_type must be 'reported' or 'placed', got {event_type!r}"
            )

        object_id = self._resolve_object_id(cls, required=True)
        try:
            validated_slot = self.slot_validator.validate(slot_id, required=True)
            recorded_at_norm = normalize_hmc_timestamp(recorded_at)
            occurred_at_norm = normalize_hmc_timestamp(occurred_at)
        except ValueError as exc:
            raise HmcBridgeError(str(exc)) from exc

        if recorded_at_norm is None:
            raise HmcBridgeError("recorded_at is required for confirmed speech")

        evidence_ref, evidence_status = self._validate_evidence(
            evidence_path, required=False
        )

        event: dict[str, Any] = {
            "schema_version": "0.1",
            "scenario_id": self.scenario_id,
            "household_id": self.scope["household_id"],
            "user_id": self.scope["user_id"],
            "event_id": event_id_clean,
            "event_type": event_type,
            "source_type": "user_report",
            "object_id": object_id,
            "location_id": validated_slot,
            "occurred_at": occurred_at_norm,
            "recorded_at": recorded_at_norm,
            "evidence_ref": evidence_ref,
            "supersedes": None,
            "correction": None,
        }
        if instance_id is not None:
            event["instance_id"] = instance_id

        if expected_epoch is not None:
            receipt = self.engine.ingest(
                self.scope, event, expected_epoch=expected_epoch
            )
        else:
            receipt = self.engine.ingest(self.scope, event)
        self.evidence_metadata[event_id_clean] = {
            "event_id": event_id_clean,
            "raw_cls": cls,
            "canonical_object_id": object_id,
            "hmc_action": event_type,
            "instance_id": 1 if instance_id is None else instance_id,
            "agreed": True,
            "self_report": bool(self_report),
            "is_medication_intake": bool(is_medication_intake),
            "raw_utterance": raw_utterance,
            "evidence_path": evidence_ref,
            "evidence_status": evidence_status,
        }
        return {"ingested": True, "event": event, "receipt": receipt}

    def query(
        self,
        cls: str | None = None,
        *,
        intent: str = "locate",
        instance_id: int | None = None,
        knowledge_as_of: str | None = None,
        event_time_range: Mapping[str, Any] | None = None,
        context_time: str | None = None,
        scope: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Query MemoryEngine with HMC vocabulary, timestamp, and instance_id support."""
        target_scope = self.scope if scope is None else dict(scope)
        request: dict[str, Any] = {"intent": intent}
        if cls is not None:
            request["object_id"] = self._resolve_object_id(cls, required=True)
        if instance_id is not None:
            request["instance_id"] = instance_id
        try:
            if knowledge_as_of is not None:
                request["knowledge_as_of"] = normalize_hmc_timestamp(knowledge_as_of)
            if context_time is not None:
                request["context_time"] = normalize_hmc_timestamp(context_time)
            if event_time_range is not None:
                normalized_range: dict[str, str | None] = {}
                for bound in ("start", "end"):
                    if bound in event_time_range:
                        normalized_range[bound] = normalize_hmc_timestamp(
                            event_time_range[bound]
                        )
                request["event_time_range"] = normalized_range
        except ValueError as exc:
            raise HmcBridgeError(str(exc)) from exc
        return self.engine.query(target_scope, request)

    def get_clear_epoch(self, scope: Mapping[str, Any] | None = None) -> int:
        """Return the current clear_epoch for this adapter's scope (or an explicit scope)."""
        target_scope = self.scope if scope is None else dict(scope)
        return self.engine.get_clear_epoch(target_scope)

    def clear_scope(self, scope: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Clear all records/projections in scope and advance its clear_epoch (G-08)."""
        target_scope = self.scope if scope is None else dict(scope)
        outcome = self.engine.clear_scope(target_scope)
        if (
            target_scope.get("household_id") == self.scope["household_id"]
            and target_scope.get("user_id") == self.scope["user_id"]
        ):
            self.evidence_metadata.clear()
        return outcome

    def forget(
        self,
        cls: str,
        *,
        instance_id: int | None = None,
        scope: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Selectively forget an object (or a single instance_id) in MemoryEngine."""
        target_scope = self.scope if scope is None else dict(scope)
        object_id = self._resolve_object_id(cls, required=True)
        selector: dict[str, Any] = {"object_id": object_id}
        if instance_id is not None:
            selector["instance_id"] = instance_id
        return self.engine.forget(target_scope, selector)


def _collect_usable_evidence_refs(
    claims: Sequence[Mapping[str, Any]],
    *,
    evidence_refs_by_event: Mapping[str, str | None] | None,
    repo_root: Path | None,
    check_photo_on_disk: bool,
) -> list[str]:
    candidates: list[str] = []
    for claim in claims:
        direct_ref = claim.get("evidence_ref")
        if isinstance(direct_ref, str) and direct_ref.strip():
            candidates.append(direct_ref.strip())
        if evidence_refs_by_event:
            for eid in claim.get("source_event_ids") or ():
                ref = evidence_refs_by_event.get(eid)
                if isinstance(ref, str) and ref.strip():
                    candidates.append(ref.strip())

    usable: list[str] = []
    seen: set[str] = set()
    for ref in candidates:
        if repo_root is not None:
            normalized, status = validate_evidence_path(
                ref,
                repo_root=Path(repo_root),
                must_exist=check_photo_on_disk,
            )
            if status != "ok" or normalized is None:
                continue
            ref_clean = normalized
        elif check_photo_on_disk:
            # Without repo_root we cannot verify file existence on disk.
            continue
        else:
            ref_clean = ref
        if ref_clean not in seen:
            seen.add(ref_clean)
            usable.append(ref_clean)
    return usable


def _sanitize_unknown_note(
    note: str,
    *,
    object_name: str,
    slot_labels: Mapping[str, str] | None,
) -> str:
    text = note
    if slot_labels:
        for slot_id, label in slot_labels.items():
            text = text.replace(slot_id, label)
    if "尚未分开" in text:
        return "同类物品尚未分离或区分，当前无法确认准确位置"
    if "被遮挡" in text:
        return "画面曾被遮挡，当前位置无法完全确认"
    if "被移走" in text:
        return "物品已被拿走，后续去向未知"
    if "口述与视觉未对齐" in text:
        return "口述位置与摄像头记录不一致"
    if "已被用户撤回" in text:
        return "早前的口述记录已撤回"
    if "已被用户删除" in text:
        return f"{object_name}的历史记录已清除"
    if "不可用" in text:
        return "摄像头暂时不可用"
    if "当前位置未知" in text:
        return "目前无法确认最新位置"
    if "未见放入" in text:
        return "摄像头暂未看到放入过程"
    return "记录信息尚不完整，请结合现场确认"


def render_spoken_answer(
    answer: Mapping[str, Any],
    *,
    object_id: str | None = None,
    slot_labels: Mapping[str, str] | None = None,
    object_labels: Mapping[str, str] | None = None,
    repo_root: Path | None = None,
    check_photo_on_disk: bool = False,
    evidence_refs_by_event: Mapping[str, str | None] | None = None,
) -> dict[str, Any]:
    """Render an A0 structured answer into elder-friendly Chinese speech.

    Covers all five A0 statuses (``supported``, ``partial``, ``unknown``,
    ``clarify``, ``unavailable``), hides internal English enums, and omits
    any mention of photos when ``check_photo_on_disk=True`` finds them absent.
    """
    status = str(answer.get("answer_status") or "unknown")
    claims = list(answer.get("claims") or ())
    raw_unknowns = [str(item) for item in (answer.get("unknowns") or ())]

    inferred_obj_id = object_id
    if inferred_obj_id is None:
        for claim in claims:
            if claim.get("object_id"):
                inferred_obj_id = str(claim["object_id"])
                break

    obj_name = object_label(inferred_obj_id, object_labels)
    usable_refs = _collect_usable_evidence_refs(
        claims,
        evidence_refs_by_event=evidence_refs_by_event,
        repo_root=repo_root,
        check_photo_on_disk=check_photo_on_disk,
    )
    photo_hint = "，您可以看留存照片确认一下" if usable_refs else ""

    uncertainty_notes: list[str] = []
    for raw in raw_unknowns:
        sanitized = _sanitize_unknown_note(
            raw, object_name=obj_name, slot_labels=slot_labels
        )
        if sanitized not in uncertainty_notes:
            uncertainty_notes.append(sanitized)

    if status == "supported":
        distinct_instances = {
            c.get("instance_id") for c in claims if c.get("instance_id") is not None
        }
        distinct_locs = [
            slot_label(c.get("location_id"), slot_labels)
            for c in claims
            if c.get("location_id")
        ]
        unique_locs: list[str] = []
        for loc in distinct_locs:
            if loc not in unique_locs:
                unique_locs.append(loc)
        if len(claims) > 1 and (len(distinct_instances) > 1 or len(unique_locs) > 1):
            joined = "、".join(unique_locs) if unique_locs else "多个位置"
            spoken = (
                f"目前看到有多件{obj_name}，分别在{joined}，"
                f"您要找哪一件呢{photo_hint}？"
            )
        else:
            primary = claims[0] if claims else {}
            loc_name = slot_label(primary.get("location_id"), slot_labels)
            when = _format_spoken_time(primary.get("occurred_at"))
            if when:
                spoken = f"{obj_name}在{loc_name}，最后一次是在{when}看到的{photo_hint}。"
            else:
                spoken = f"{obj_name}在{loc_name}{photo_hint}。"
    elif status == "partial":
        visual_obs = [
            c for c in claims if c.get("event_type") in {"first_seen", "placed"} and c.get("location_id")
        ]
        report_claims = [c for c in claims if c.get("event_type") == "reported"]
        occluded_claims = [c for c in claims if c.get("event_type") == "occluded"]
        removed_claims = [c for c in claims if c.get("event_type") == "removed"]
        unseparated_claims = [c for c in claims if c.get("event_type") == "unseparated"]
        has_conflict = any("未对齐" in item for item in raw_unknowns) or (
            bool(visual_obs)
            and bool(report_claims)
            and visual_obs[-1].get("location_id") != report_claims[-1].get("location_id")
        )

        if unseparated_claims:
            unsep_loc = unseparated_claims[-1].get("location_id") or (
                visual_obs[-1].get("location_id") if visual_obs else None
            )
            loc_name = slot_label(unsep_loc, slot_labels)
            spoken = (
                f"在{loc_name}附近看到{obj_name}尚未与周围物品分离，"
                f"暂时分不清具体位置，建议您过去确认一下{photo_hint}。"
            )
            if "存在未分离或未区分的同类物品" not in uncertainty_notes:
                uncertainty_notes.append("存在未分离或未区分的同类物品")
        elif has_conflict:
            vis_claim = visual_obs[-1] if visual_obs else (claims[0] if claims else {})
            rep_claim = report_claims[-1] if report_claims else (claims[-1] if len(claims) > 1 else {})
            vis_loc = slot_label(vis_claim.get("location_id"), slot_labels)
            rep_loc = slot_label(rep_claim.get("location_id"), slot_labels)
            vis_when = _format_spoken_time(vis_claim.get("occurred_at"))
            vis_part = f"摄像头在{vis_when}看到{obj_name}在{vis_loc}" if vis_when else f"摄像头看到{obj_name}在{vis_loc}"
            spoken = f"{vis_part}，不过您之前说放在了{rep_loc}，两边记录不一致，建议这两个地方都找找看{photo_hint}。"
        elif occluded_claims:
            when = _format_spoken_time(occluded_claims[-1].get("occurred_at"))
            if visual_obs:
                loc_name = slot_label(visual_obs[-1].get("location_id"), slot_labels)
                time_part = f"{when}之后" if when else "后来"
                spoken = f"{obj_name}之前在{loc_name}，但{time_part}画面被遮挡住了，现在不确定还在不在那里{photo_hint}。"
            else:
                spoken = f"{obj_name}的画面被遮挡住了，现在暂时不确定在哪里{photo_hint}。"
        elif removed_claims:
            when = _format_spoken_time(removed_claims[-1].get("occurred_at"))
            if visual_obs:
                loc_name = slot_label(visual_obs[-1].get("location_id"), slot_labels)
                time_part = f"{when}" if when else "后来"
                spoken = f"{obj_name}之前在{loc_name}，不过{time_part}看到被拿走了，现在还不确定在哪里{photo_hint}。"
            else:
                spoken = f"看到{obj_name}被拿走了，目前还不确定放去了哪里{photo_hint}。"
        elif report_claims or visual_obs:
            ref_claim = report_claims[-1] if report_claims else visual_obs[-1]
            loc_name = slot_label(ref_claim.get("location_id"), slot_labels)
            spoken = f"您之前说过{obj_name}放在{loc_name}，但摄像头还没有确认到，目前不能完全确定{photo_hint}。"
        else:
            spoken = f"目前只查到{obj_name}的部分线索，还不能完全确定最新位置{photo_hint}。"
    elif status == "clarify":
        spoken = "您能再说一下要找哪件东西吗？比如钥匙、眼镜或者药盒。"
    elif status == "unavailable":
        spoken = f"现在摄像头暂时连不上，没办法帮您查看{obj_name}的最新位置，请稍后再试。"
    else:
        if any("删除" in item for item in raw_unknowns):
            spoken = f"您之前已经清除了{obj_name}的记录，目前没有可以查到的位置。"
        else:
            spoken = f"目前没有查到{obj_name}的位置记录，暂时不确定它在哪里。"

    return {
        "spoken_text": spoken,
        "answer_status": status,
        "usable_evidence_refs": usable_refs,
        "uncertainty_notes": uncertainty_notes,
    }
