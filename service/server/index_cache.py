"""Private observations and a backwards-compatible, complete index snapshot."""
import json
import math
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

# Existing upstream cardinality requirements, applied to unique normalized symbols.
INDEXES = {"sp500": ("S&P 500", 450), "nasdaq100": ("Nasdaq-100", 90)}
MAX_AGE = 7 * 86400


def source_path(path, name):
    return path.with_name(f"{path.stem}.{name}.v1.json")


@contextmanager
def refresh_lock(path):
    """One writer across workers. Readers never see a partially written file."""
    path.parent.mkdir(exist_ok=True)
    with path.with_suffix(".refresh.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield  # closing releases the lock, including on process exit


def publish(path, data):
    encoded = json.dumps(data, ensure_ascii=True, allow_nan=False, sort_keys=True)
    out = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(out.name)
    try:
        with out:
            out.write(encoded.encode("ascii"))
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _timestamp(value):
    # Reject bool, NaN and numbers outside the UTC datetime range before arithmetic.
    return type(value) in (float, int) and 0 < value <= 253402300799


def complete(data, sources, now, ttl, *, legacy=False):
    """Legacy aggregate is indivisible. Never split it or infer a source date."""
    if not isinstance(data, dict) or not sources or data.get("sources") != list(sources.values()):
        return False
    at = data.get("fetched_at")
    if not _timestamp(at) or not 0 <= now - at <= ttl:
        return False
    if "observations" in data or not legacy:
        dates = data.get("observations")
        if (not isinstance(dates, dict) or dates.keys() != sources.keys()
                or not all(_timestamp(v) and 0 <= now - v <= ttl for v in dates.values())
                or min(dates.values()) != at):
            return False
    members = data.get("members")
    if not isinstance(members, dict):
        return False
    counts = {INDEXES[key][0]: 0 for key in sources}
    for symbol, member in members.items():
        if (not isinstance(symbol, str) or not re.fullmatch(r"[A-Z][A-Z0-9-]{0,9}", symbol)
                or not isinstance(member, dict) or member.get("symbol") != symbol
                or not isinstance(member.get("company"), str) or not member["company"].strip()):
            return False
        labels = member.get("indexes")
        if (not isinstance(labels, list) or not labels
                or labels != [label for label in counts if label in labels]):
            return False
        for label in labels:
            counts[label] += 1
        cap = member.get("market_cap")
        if cap is not None and (type(cap) not in (float, int) or cap < 0 or (type(cap) is float and not math.isfinite(cap))):
            return False
    return all(counts[INDEXES[key][0]] >= INDEXES[key][1] for key in sources)


def read_source(path, key, url, now, ttl):
    try:
        data = json.loads(source_path(path, key).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if complete(data, {key: url}, now, ttl):
        return data
    return None


def combine(parts, sources):
    observations = {}
    members = {}
    for key in sources:
        part = parts[key]
        observations[key] = part["fetched_at"]
        for symbol, item in part["members"].items():
            if symbol not in members:
                members[symbol] = dict(item, indexes=list(item["indexes"]))
            else:
                members[symbol]["indexes"].extend(item["indexes"])
                if item.get("market_cap") is not None:
                    members[symbol]["market_cap"] = item["market_cap"]
    return dict(fetched_at=min(observations.values()), sources=list(sources.values()),
                observations=observations, members=members)
