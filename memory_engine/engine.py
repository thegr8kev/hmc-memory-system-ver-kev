"""SQLite persistence and the public A0 memory engine."""

from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sqlite3

from .projection import (
    effective_events, event_instance_id, event_order, in_range, location_answer, object_state,
    preference_answer, result,
)
from .records import (
    ConflictError, ForgottenRecordError, ScopeError, StaleBatchError, ValidationError, check_scope,
    event_range, fingerprint, json_text, mapping, normalize_event,
    normalize_preference, positive_int, scope_key, string, timestamp,
)


SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    household_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    record_id TEXT NOT NULL,
    object_id TEXT,
    source_type TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    digest TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE (household_id, user_id, kind, record_id)
);
CREATE INDEX IF NOT EXISTS records_cutoff ON records(household_id, user_id, recorded_at);
CREATE INDEX IF NOT EXISTS records_object ON records(household_id, user_id, object_id, kind);
CREATE TABLE IF NOT EXISTS projections (
    household_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    object_id TEXT NOT NULL,
    state TEXT NOT NULL,
    PRIMARY KEY (household_id, user_id, object_id)
);
CREATE TABLE IF NOT EXISTS forgotten (
    household_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    namespace TEXT NOT NULL,
    digest TEXT NOT NULL,
    PRIMARY KEY (household_id, user_id, namespace, digest)
);
CREATE TABLE IF NOT EXISTS scope_epochs (
    household_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    clear_epoch INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (household_id, user_id)
);
"""

SCOPE_SQL = "household_id = ? AND user_id = ?"


def _instance_states(effective, retracted):
    effective_by_inst = defaultdict(list)
    retracted_by_inst = defaultdict(list)
    for event in effective:
        effective_by_inst[event_instance_id(event)].append(event)
    for event in retracted:
        retracted_by_inst[event_instance_id(event)].append(event)
    inst_ids = sorted(effective_by_inst.keys() | retracted_by_inst.keys())
    return {
        inst_id: object_state(effective_by_inst[inst_id], retracted_by_inst[inst_id])
        for inst_id in inst_ids
    }


class MemoryEngine:
    """Callers authenticate the scope and use one instance per thread."""

    def __init__(self, db_path=":memory:"):
        self._db = sqlite3.connect(db_path, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA secure_delete = ON")
            self._db.executescript(SCHEMA)
        except BaseException:
            self._db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self._db.close()

    @contextmanager
    def _transaction(self, *, write=False):
        self._db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise

    def _record(self, scope, kind, record_id):
        return self._db.execute(
            f"SELECT * FROM records WHERE {SCOPE_SQL} AND kind = ? AND record_id = ?",
            (*scope, kind, record_id),
        ).fetchone()

    def _object_events(self, scope, object_id):
        return [
            json.loads(row["payload"]) for row in self._db.execute(
                f"""SELECT payload FROM records WHERE {SCOPE_SQL}
                    AND kind = 'event' AND object_id = ? ORDER BY sequence""",
                (*scope, object_id),
            )
        ]

    def _is_forgotten(self, scope, namespace, record_id):
        return self._db.execute(
            f"SELECT 1 FROM forgotten WHERE {SCOPE_SQL} AND namespace = ? AND digest = ?",
            (*scope, namespace, fingerprint(record_id)),
        ).fetchone() is not None

    def _get_clear_epoch(self, scope):
        row = self._db.execute(
            f"SELECT clear_epoch FROM scope_epochs WHERE {SCOPE_SQL}", scope
        ).fetchone()
        return int(row["clear_epoch"]) if row is not None else 0

    def get_clear_epoch(self, scope):
        scope = scope_key(scope)
        with self._transaction():
            return self._get_clear_epoch(scope)

    def clear_scope(self, scope):
        scope = scope_key(scope)
        with self._transaction(write=True):
            deleted = self._db.execute(
                f"DELETE FROM records WHERE {SCOPE_SQL}", scope
            ).rowcount
            self._db.execute(
                f"DELETE FROM projections WHERE {SCOPE_SQL}", scope
            )
            new_epoch = self._get_clear_epoch(scope) + 1
            self._db.execute(
                """INSERT INTO scope_epochs (household_id, user_id, clear_epoch)
                   VALUES (?, ?, ?)
                   ON CONFLICT(household_id, user_id) DO UPDATE SET clear_epoch = excluded.clear_epoch""",
                (*scope, new_epoch),
            )
            return {"clear_epoch": new_epoch, "deleted_records": deleted}

    def _save_projection(self, scope, object_id, events):
        if not events:
            self._db.execute(
                f"DELETE FROM projections WHERE {SCOPE_SQL} AND object_id = ?", (*scope, object_id)
            )
            return
        states = _instance_states(*effective_events(events))
        if not states:
            self._db.execute(
                f"DELETE FROM projections WHERE {SCOPE_SQL} AND object_id = ?", (*scope, object_id)
            )
            return
        if list(states.keys()) == [1]:
            stored = states[1]
        else:
            stored = {"instances": {str(inst_id): state for inst_id, state in states.items()}}
        self._db.execute(
            """INSERT INTO projections VALUES (?, ?, ?, ?)
               ON CONFLICT(household_id, user_id, object_id) DO UPDATE SET state = excluded.state""",
            (*scope, object_id, json_text(stored)),
        )

    def _load_instances_projection(self, scope, object_id):
        row = self._db.execute(
            f"SELECT state FROM projections WHERE {SCOPE_SQL} AND object_id = ?", (*scope, object_id)
        ).fetchone()
        if row is None:
            return {}
        raw = json.loads(row["state"])
        if isinstance(raw, dict) and "instances" in raw and isinstance(raw["instances"], dict):
            return {int(k): v for k, v in raw["instances"].items()}
        return {1: raw}

    def _load_projection(self, scope, object_id, *, instance_id=None):
        instances = self._load_instances_projection(scope, object_id)
        if instance_id is not None:
            return instances.get(instance_id, object_state([], []))
        if not instances:
            return object_state([], [])
        if list(instances.keys()) == [1]:
            return instances[1]
        return {"instances": instances}

    def ingest(self, scope, event, *, expected_epoch=None):
        """Identical retries return the original write receipt."""
        scope = scope_key(scope)
        event = mapping(event, "record")
        check_scope(scope, event)
        if expected_epoch is not None and (
            not isinstance(expected_epoch, int) or isinstance(expected_epoch, bool) or expected_epoch < 0
        ):
            raise ValidationError("expected_epoch must be a non-negative integer")
        kind = "preference" if "profile_item_id" in event and "event_id" not in event else "event"
        with self._transaction(write=True):
            if expected_epoch is not None:
                current_epoch = self._get_clear_epoch(scope)
                if expected_epoch != current_epoch:
                    raise StaleBatchError(
                        f"expected_epoch {expected_epoch} does not match current clear_epoch {current_epoch}"
                    )
            return self._append(scope, kind, event)

    def _append(self, scope, kind, payload):
        key = "event_id" if kind == "event" else "profile_item_id"
        record_id = string(payload.get(key), key)
        digest = fingerprint(payload)
        if self._is_forgotten(scope, kind, record_id):
            raise ForgottenRecordError(f"{key} belongs to a forgotten record")

        saved = self._record(scope, kind, record_id)
        if saved is not None:
            if saved["digest"] != digest:
                raise ConflictError(f"{key} already exists with a different payload")
            return {key: record_id, "recorded_at": saved["recorded_at"]}

        normalize = normalize_event if kind == "event" else normalize_preference
        record = normalize(payload)
        if record.get("supersedes") is not None:
            self._check_target(scope, kind, record)

        self._db.execute(
            """INSERT INTO records
               (household_id, user_id, kind, record_id, object_id, source_type, recorded_at, digest, payload)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                *scope, kind, record_id, record.get("object_id") if kind == "event" else None,
                record["source_type"] if kind == "event" else record["source"],
                record["recorded_at"], digest, json_text(record),
            ),
        )
        if kind == "event" and record["object_id"] is not None:
            object_id = record["object_id"]
            self._save_projection(scope, object_id, self._object_events(scope, object_id))
        return {key: record_id, "recorded_at": record["recorded_at"]}

    def _check_target(self, scope, kind, record):
        target = self._record(scope, kind, record["supersedes"])
        if target is None:
            raise ValidationError("supersedes must identify an existing record in this scope")
        if record["recorded_at"] < target["recorded_at"]:
            raise ValidationError("a correction cannot be recorded before its target")
        if kind == "event":
            if record["object_id"] != target["object_id"]:
                raise ValidationError("a correction must use the target object's ID")
            original = json.loads(target["payload"])
            if (
                record.get("instance_id") is not None
                and original.get("instance_id") is not None
                and record["instance_id"] != original["instance_id"]
            ):
                raise ValidationError("a correction must use the target instance_id")
            if record["correction"]["type"] == "amend":
                if original["event_type"] in {"corrected", "device_unavailable"}:
                    raise ValidationError("only observations or reports can receive a location amendment")

    def correct(self, scope, target_event_id, correction):
        """Compact corrections bind the caller's scope and the target's object."""
        scope = scope_key(scope)
        target_event_id = string(target_event_id, "target_event_id")
        correction = mapping(correction, "correction")

        if correction.get("event_type") == "corrected":
            if correction.get("supersedes") != target_event_id:
                raise ValidationError("correction does not refer to the specified target_event_id")
            check_scope(scope, correction)
            with self._transaction(write=True):
                return self._append(scope, "event", correction)

        permitted = {
            "event_id", "type", "target_event_id", "recorded_at", "occurred_at", "location_id",
            "evidence_ref", "object_id", "instance_id", "household_id", "user_id",
        }
        if correction.keys() - permitted:
            raise ValidationError("unexpected compact correction fields")
        if correction.get("target_event_id", target_event_id) != target_event_id:
            raise ValidationError("correction does not refer to the specified target_event_id")
        for field, identity in zip(("household_id", "user_id"), scope):
            if correction.get(field, identity) != identity:
                raise ScopeError("correction is outside the supplied scope")

        with self._transaction(write=True):
            row = self._record(scope, "event", target_event_id)
            if row is None:
                raise ValidationError("target_event_id must identify an existing event in this scope")
            target = json.loads(row["payload"])
            if correction.get("object_id", target["object_id"]) != target["object_id"]:
                raise ValidationError("a correction must use the target object's ID")
            if "instance_id" in correction and correction["instance_id"] is not None:
                correction_inst = positive_int(correction["instance_id"], "instance_id")
                if target.get("instance_id") is not None and correction_inst != target["instance_id"]:
                    raise ValidationError("a correction must use the target instance_id")
            payload = {
                "schema_version": "0.1", "scenario_id": target["scenario_id"],
                "household_id": scope[0], "user_id": scope[1],
                "event_id": correction.get("event_id"), "event_type": "corrected",
                "source_type": "user_report", "object_id": target["object_id"],
                "location_id": correction.get("location_id"), "evidence_ref": correction.get("evidence_ref"),
                "occurred_at": correction.get("occurred_at"), "recorded_at": correction.get("recorded_at"),
                "supersedes": target_event_id,
                "correction": {"type": correction.get("type"), "target_event_id": target_event_id},
            }
            if target.get("instance_id") is not None:
                payload["instance_id"] = target["instance_id"]
            return self._append(scope, "event", payload)

    def query(self, scope, request):
        """Occurrence bounds are inclusive."""
        scope = scope_key(scope)
        request = mapping(request, "request")
        if "scope" in request and scope_key(request["scope"]) != scope:
            raise ScopeError("request is outside the supplied scope")
        cutoff = request.get("knowledge_as_of", datetime.now(timezone.utc).isoformat())
        cutoff = timestamp(cutoff, "knowledge_as_of")
        bounds = event_range(request.get("event_time_range"))
        intent = request.get("intent")
        with self._transaction():
            rows = list(self._db.execute(
                f"SELECT * FROM records WHERE {SCOPE_SQL} AND recorded_at <= ? ORDER BY sequence",
                (*scope, cutoff),
            ))
            forgotten_count = self._db.execute(
                f"SELECT COUNT(*) FROM forgotten WHERE {SCOPE_SQL}", scope
            ).fetchone()[0]
            if intent == "greet_check":
                context_time = timestamp(request.get("context_time", cutoff), "context_time")
                preferences = [json.loads(row["payload"]) for row in rows if row["kind"] == "preference"]
                answer = preference_answer(preferences, context_time)
            elif intent == "locate" and isinstance(request.get("object_id"), str) and request["object_id"].strip():
                instance_id = request.get("instance_id")
                if instance_id is not None:
                    instance_id = positive_int(instance_id, "instance_id")
                events = [json.loads(row["payload"]) for row in rows if row["kind"] == "event"]
                answer = self._locate(scope, request["object_id"], cutoff, bounds, events, instance_id=instance_id)
            else:
                prompt = "请明确要查找的物品实例" if intent == "locate" else "请明确查询意图"
                answer = result("clarify", unknowns=[prompt])
            clear_epoch = self._get_clear_epoch(scope)
            revision_input = [forgotten_count, [row["digest"] for row in rows]]
            if clear_epoch > 0:
                revision_input.append(clear_epoch)
            answer["memory_revision"] = fingerprint(revision_input)
            return answer

    def _locate(self, scope, object_id, cutoff, bounds, events, *, instance_id=None):
        effective, retracted = effective_events(events)
        scoped_visuals = [
            event for event in effective if event["source_type"] == "visual" and in_range(event, bounds)
        ]
        outages = (
            event for event in effective
            if event["source_type"] == "system" and event["object_id"] in (None, object_id)
            and (instance_id is None or event.get("instance_id") in (None, instance_id))
            and in_range(event, bounds)
        )
        outage = max(outages, key=event_order, default=None)
        if outage is not None and any(
            event["occurred_at"] is not None
            and (outage["object_id"] is None or event["object_id"] == object_id)
            and (instance_id is None or event_instance_id(event) == instance_id)
            and event_order(event) > event_order(outage) for event in scoped_visuals
        ):
            outage = None

        future_object_events = self._db.execute(
            f"""SELECT 1 FROM records WHERE {SCOPE_SQL} AND kind = 'event'
                AND object_id = ? AND recorded_at > ? LIMIT 1""",
            (*scope, object_id, cutoff),
        ).fetchone()
        source_events = {event["event_id"]: event for event in events}
        if bounds is None and future_object_events is None:
            instances = self._load_instances_projection(scope, object_id)
        else:
            instances = _instance_states(
                [event for event in effective if event["object_id"] == object_id and in_range(event, bounds)],
                [event for event in retracted if event["object_id"] == object_id and in_range(event, bounds)],
            )

        if instance_id is not None:
            state = instances.get(instance_id, object_state([], []))
            forgotten = (
                self._is_forgotten(scope, "object", object_id)
                or self._is_forgotten(scope, "instance", [object_id, instance_id])
            )
            return location_answer(
                object_id, state, outage, source_events=source_events,
                forgotten=forgotten, any_visual=bool(scoped_visuals), ranged=bounds is not None,
            )

        if not instances or list(instances.keys()) == [1]:
            state = instances.get(1, object_state([], []))
            forgotten = (
                self._is_forgotten(scope, "object", object_id)
                or (not instances and self._is_forgotten(scope, "instance", [object_id, 1]))
            )
            return location_answer(
                object_id, state, outage, source_events=source_events,
                forgotten=forgotten, any_visual=bool(scoped_visuals), ranged=bounds is not None,
            )

        if outage is not None:
            return location_answer(
                object_id, object_state([], []), outage, source_events=source_events,
                forgotten=False, any_visual=bool(scoped_visuals), ranged=bounds is not None,
            )

        answers = []
        claims = []
        unknowns = []
        seen_unknowns = set()
        any_unseparated = False
        for inst_id in sorted(instances.keys()):
            inst_state = instances[inst_id]
            if inst_state["visibility"] == "unseparated":
                any_unseparated = True
            inst_forgotten = (
                self._is_forgotten(scope, "object", object_id)
                or self._is_forgotten(scope, "instance", [object_id, inst_id])
            )
            inst_answer = location_answer(
                object_id, inst_state, outage, source_events=source_events,
                forgotten=inst_forgotten, any_visual=bool(scoped_visuals), ranged=bounds is not None,
            )
            answers.append(inst_answer)
            claims.extend(inst_answer["claims"])
            for item in inst_answer["unknowns"]:
                if item not in seen_unknowns:
                    seen_unknowns.add(item)
                    unknowns.append(item)

        if all(ans["answer_status"] == "supported" for ans in answers) and not unknowns and not any_unseparated:
            status = "supported"
        elif all(ans["answer_status"] == "unknown" for ans in answers) and not claims:
            status = "unknown"
        else:
            status = "partial"
        return result(status, claims, unknowns)

    def forget(self, scope, selector):
        """Deletion applies even to historical snapshots (A0 §5)."""
        scope = scope_key(scope)
        selector = mapping(selector, "selector")
        if "object_id" not in selector or selector.keys() - {"object_id", "instance_id"}:
            raise ValidationError("forget expects an object_id selector")
        object_id = string(selector["object_id"], "object_id")
        instance_id = selector.get("instance_id")
        if instance_id is not None:
            instance_id = positive_int(instance_id, "instance_id")
        with self._transaction(write=True):
            events = self._object_events(scope, object_id)
            if instance_id is None:
                if events:
                    tombstones = [("object", fingerprint(object_id))]
                    tombstones.extend(("event", fingerprint(event["event_id"])) for event in events)
                    self._db.executemany(
                        "INSERT OR IGNORE INTO forgotten VALUES (?, ?, ?, ?)",
                        [(*scope, namespace, digest) for namespace, digest in tombstones],
                    )
                    self._db.execute(
                        f"DELETE FROM records WHERE {SCOPE_SQL} AND kind = 'event' AND object_id = ?",
                        (*scope, object_id),
                    )
                    self._save_projection(scope, object_id, [])
                return {"deleted_count": len(events)}

            to_delete_ids = {event["event_id"] for event in events if event_instance_id(event) == instance_id}
            changed = True
            while changed:
                changed = False
                for event in events:
                    if event["event_id"] not in to_delete_ids and event.get("supersedes") in to_delete_ids:
                        to_delete_ids.add(event["event_id"])
                        changed = True
            to_delete = [event for event in events if event["event_id"] in to_delete_ids]
            if to_delete:
                tombstones = [("instance", fingerprint([object_id, instance_id]))]
                tombstones.extend(("event", fingerprint(event["event_id"])) for event in to_delete)
                self._db.executemany(
                    "INSERT OR IGNORE INTO forgotten VALUES (?, ?, ?, ?)",
                    [(*scope, namespace, digest) for namespace, digest in tombstones],
                )
                self._db.executemany(
                    f"DELETE FROM records WHERE {SCOPE_SQL} AND kind = 'event' AND record_id = ?",
                    [(*scope, event["event_id"]) for event in to_delete],
                )
                remaining = [event for event in events if event["event_id"] not in to_delete_ids]
                self._save_projection(scope, object_id, remaining)
            return {"deleted_count": len(to_delete)}

    def get_state(self, scope, object_id, *, instance_id=None):
        scope = scope_key(scope)
        object_id = string(object_id, "object_id")
        if instance_id is not None:
            instance_id = positive_int(instance_id, "instance_id")
        with self._transaction():
            return self._load_projection(scope, object_id, instance_id=instance_id)

    def get_instances_state(self, scope, object_id):
        scope = scope_key(scope)
        object_id = string(object_id, "object_id")
        with self._transaction():
            return self._load_instances_projection(scope, object_id)

    def audit_log(self, scope, *, object_id=None, knowledge_as_of=None):
        """Include inactive originals in occurrence order."""
        parameters = scope_key(scope)
        statement = f"SELECT payload FROM records WHERE {SCOPE_SQL} AND kind = 'event'"
        if object_id is not None:
            statement += " AND object_id = ?"
            parameters += (string(object_id, "object_id"),)
        if knowledge_as_of is not None:
            statement += " AND recorded_at <= ?"
            parameters += (timestamp(knowledge_as_of, "knowledge_as_of"),)
        with self._transaction():
            rows = self._db.execute(statement + " ORDER BY sequence", parameters)
            return sorted((json.loads(row["payload"]) for row in rows), key=event_order)

    def rebuild_projections(self):
        with self._transaction(write=True):
            self._db.execute("DELETE FROM projections")
            objects = defaultdict(list)
            for row in self._db.execute(
                """SELECT household_id, user_id, object_id, payload FROM records
                   WHERE kind = 'event' AND object_id IS NOT NULL ORDER BY sequence"""
            ):
                key = (row["household_id"], row["user_id"], row["object_id"])
                objects[key].append(json.loads(row["payload"]))
            for (household, user, object_id), events in objects.items():
                self._save_projection((household, user), object_id, events)
            return len(objects)
