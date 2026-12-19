"""Pure projection for a future trusted app-only controller adapter. No I/O.

Inputs are normalized observations, NOT a guessed schema for an installed
journal. See docs/app-only-observer.rst. No production caller is installed.
"""
import hashlib
import re


PHASE = "APP_COMPLETE_BACKUP_PAUSED"
ROLES = {"api", "monitor", "scanner", "telegram"}


def project(current, terminal, *, now):
    """Return a redacted receipt or None. The caller supplies a locked snapshot."""
    if type(current) is not dict or type(terminal) is not dict or type(now) is not int:
        return None
    sha, attempt, image = (current.get(key) for key in ("sha", "attempt_id", "image_id"))
    if not all(isinstance(value, str) and re.fullmatch(pattern, value)
               for value, pattern in ((sha, "[0-9a-f]{40}"), (attempt, "[0-9a-f]{32}"),
                                      (image, "sha256:[0-9a-f]{64}"))):
        return None
    if (current.get("backups_paused") is not True or current.get("failed_or_superseded") is not False
            or terminal.get("phase") != PHASE or current.get("phase") != PHASE
            or current.get("candidate_verified") is not True):
        return None
    roles = current.get("healthy_role_images")
    if type(roles) is not dict or set(roles) != ROLES or any(v != image for v in roles.values()):
        return None
    for key in ("sha", "attempt_id", "image_id", "readiness_run_id", "readiness_run_attempt"):
        if type(terminal.get(key)) is not type(current.get(key)) or terminal.get(key) != current.get(key):
            return None
    if any(type(current.get(key)) is not int or current[key] <= 0
           for key in ("readiness_run_id", "readiness_run_attempt", "observed_at", "started_at")):
        return None
    finished = terminal.get("completed_at")
    if (type(finished) is not int or not current["started_at"] <= finished <= current["observed_at"] <= now
            or now - current["observed_at"] > 60):
        return None

    def tag(row):
        return hashlib.sha256(("app-only-v1:" + row["attempt_id"]).encode("ascii")).hexdigest()

    return dict(version=1, phase=PHASE, build_sha=sha, backups_paused=True,
                readiness_run_id=current["readiness_run_id"],
                readiness_run_attempt=current["readiness_run_attempt"],
                current_attempt_sha256=tag(current), completed_attempt_sha256=tag(terminal),
                observed_at=current["observed_at"])
