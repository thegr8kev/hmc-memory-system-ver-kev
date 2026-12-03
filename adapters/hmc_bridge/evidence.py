"""Wall-clock timestamp normalization and safe evidence path validation."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
import re


_TZ_OFFSET_RE = re.compile(r"^(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$")


def normalize_hmc_timestamp(
    ts_str: str | None,
    *,
    default_tz: str = "+08:00",
) -> str | None:
    """Normalize an HMC wall-clock timestamp to timezone-aware ISO-8601.

    - ``None`` returns ``None`` (never fabricates occurrence time).
    - Naive timestamps such as ``"2026-12-03T08:10:00"`` or
      ``"2026-12-03T09:00"`` get seconds (if omitted) and ``default_tz``.
    - Already timezone-aware ISO-8601 strings preserve their timezone.
    """
    if ts_str is None:
        return None
    if not isinstance(ts_str, str) or not ts_str.strip():
        raise ValueError("timestamp must be a non-empty string or None")
    if not isinstance(default_tz, str) or not _TZ_OFFSET_RE.match(default_tz.strip()):
        raise ValueError(f"default_tz must be 'Z' or '+HH:MM'/'-HH:MM', got {default_tz!r}")

    raw = ts_str.strip()
    tz_suffix = default_tz.strip()
    iso_candidate = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError as exc:
        raise ValueError(f"invalid ISO-8601 timestamp: {ts_str!r}") from exc

    if parsed.tzinfo is not None:
        if raw.endswith("Z"):
            return raw
        # Preserve original timezone while ensuring seconds are present.
        return parsed.isoformat(
            timespec="microseconds" if parsed.microsecond else "seconds"
        )

    timespec = "microseconds" if parsed.microsecond else "seconds"
    return f"{parsed.isoformat(timespec=timespec)}{tz_suffix}"


def validate_evidence_path(
    raw_path: str | None,
    *,
    repo_root: Path,
    allowed_roots: Sequence[Path] | None = None,
    must_exist: bool = False,
) -> tuple[str | None, str]:
    """Validate an evidence photo/clip path against HMC security rules.

    Blocks absolute paths, UNC paths, ``..`` traversal, and paths escaping
    ``repo_root`` or ``allowed_roots``. When ``must_exist=True`` and the
    target file is absent on disk, returns ``(None, "missing_file")`` so the
    speech renderer can omit broken photo references.
    """
    if raw_path is None:
        return None, "empty"
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None, "empty"

    cleaned = raw_path.strip()
    if "\x00" in cleaned:
        return None, "invalid_path"

    if cleaned.startswith("\\\\") or cleaned.startswith("//"):
        return None, "unc_path"

    if (
        cleaned.startswith("/")
        or cleaned.startswith("\\")
        or (len(cleaned) >= 2 and cleaned[1] == ":")
        or PureWindowsPath(cleaned).is_absolute()
        or PurePosixPath(cleaned).is_absolute()
    ):
        return None, "absolute_path"

    parts = [part for part in re.split(r"[\\/]+", cleaned) if part and part != "."]
    if not parts:
        return None, "empty"
    if any(part == ".." for part in parts):
        return None, "path_traversal"

    base = Path(repo_root).resolve()
    candidate = (base / Path(*parts)).resolve()

    try:
        rel_to_repo = candidate.relative_to(base)
    except ValueError:
        return None, "outside_repo_root"

    if allowed_roots is not None:
        resolved_roots = [
            (Path(root) if Path(root).is_absolute() else (base / Path(root))).resolve()
            for root in allowed_roots
        ]
        inside_allowed = False
        for root in resolved_roots:
            try:
                candidate.relative_to(root)
                inside_allowed = True
                break
            except ValueError:
                continue
        if not inside_allowed:
            return None, "outside_allowed_roots"

    if must_exist and not candidate.is_file():
        return None, "missing_file"

    return rel_to_repo.as_posix(), "ok"
