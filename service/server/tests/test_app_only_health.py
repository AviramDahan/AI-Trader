"""Offline /health → workflow tests. No controller, mount, network or configuration changes."""
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app_only_health as handoff
import routes_market
from deploy.app_only_receipt import project
from service.server.tests import test_deployment_observer as observer


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux directory and file descriptors")
NATIVE_READONLY = handoff._readonly
MODE = "AI_TRADER_APP_ONLY_HEALTH_MODE"
NOW = 1800000000
SHA = observer.SHA
LEGACY_FULL = {"version": 1, "state": "CONVENTIONAL", "build_sha": SHA}
REVOKED = {"version": 1, "state": "WITHHELD"}


@pytest.fixture
def site(tmp_path, monkeypatch):
    directory = tmp_path / "public"
    directory.mkdir(mode=0o700)
    marker = tmp_path / "marker"
    marker.write_text(observer.OLD_SHA)
    entry = directory / handoff.ENTRY
    monkeypatch.setattr(routes_market, "RELEASE_MARKER", marker)
    monkeypatch.setenv("BUILD_SHA", SHA)
    monkeypatch.setenv(MODE, "v1")
    monkeypatch.setattr(handoff, "DIRECTORY", str(directory))
    monkeypatch.setattr(handoff, "time", SimpleNamespace(time=lambda: NOW))
    # Only ownership and the mount flag are simulated; use real native files.
    monkeypatch.setattr(handoff, "OWNER_UID", os.getuid())
    monkeypatch.setattr(handoff, "_readonly", lambda fd: True)
    receipt = project(*observer.observation(), now=NOW)
    assert receipt is not None

    def replace(value):
        staged = directory / "new"
        staged.write_bytes(value if type(value) is bytes else json.dumps(value).encode())
        os.replace(staged, entry)

    app = FastAPI()
    routes_market.register_market_routes(app, None)
    with TestClient(app) as client:
        def get():
            response = client.get("/health")
            assert response.status_code == 200
            if os.environ.get(MODE):
                assert response.headers["cache-control"] == "no-store"
            return response.json()

        yield SimpleNamespace(get=get, replace=replace, receipt=receipt, entry=entry, marker=marker)


def test_default_legacy_response_never_opens_publication(site, monkeypatch):
    monkeypatch.delenv(MODE)
    monkeypatch.setattr(handoff, "_record", lambda: pytest.fail("disabled reader"))
    data = site.get()
    assert set(data) == {"status", "timestamp", "build_sha", "deployed_sha"}
    assert data["status"] == "ok" and data["build_sha"] == SHA
    assert data["deployed_sha"] == observer.OLD_SHA
    site.replace(LEGACY_FULL)
    site.marker.write_text(SHA)
    normal = site.get()
    assert set(normal) == set(data)
    assert normal["build_sha"] == normal["deployed_sha"] == SHA
    assert observer.observe(normal).namespace["verified"]
    monkeypatch.setenv(MODE, "unknown")
    assert site.get()["app_only_release"] is None


def test_first_poll_then_atomic_withdrawal(site):
    assert site.get()["app_only_release"] is None
    site.replace(site.receipt)
    data = site.get()
    assert data["app_only_release"] == site.receipt
    result = observer.observe(data)
    assert result.failure == observer.PAUSED and result.printed == [observer.ERROR]
    assert len(result.calls) == 1 and not result.namespace["verified"]
    site.replace(REVOKED)
    assert site.get()["app_only_release"] is None
    site.replace(LEGACY_FULL)
    assert site.get()["app_only_release"] is None  # No matching full marker.
    site.replace(REVOKED)
    site.marker.write_text(SHA)
    for record in (REVOKED, dict(LEGACY_FULL, build_sha=observer.OLD_SHA), dict(LEGACY_FULL, extra=True), site.receipt):
        site.replace(record)
        blocked = site.get()
        assert blocked["app_only_release"] is None
        observer.assert_failed_closed(observer.observe(blocked))
    site.entry.unlink()
    assert site.get()["app_only_release"] is None


def test_prior_conventional_record_cannot_verify_same_sha_retry(site):
    # Both the old marker and publication can outlive the original attempt.
    site.replace(LEGACY_FULL)
    site.marker.write_text(SHA)
    data = site.get()
    assert data["build_sha"] == data["deployed_sha"] == SHA
    assert data["app_only_release"] is None
    result = observer.observe(data)
    observer.assert_failed_closed(result)
    assert not result.namespace["verified"] and result.clock.now == observer.WINDOW


@pytest.mark.parametrize(("field", "value"), [
    ("build_sha", observer.OLD_SHA), ("observed_at", NOW - 61), ("observed_at", NOW + 1),
    ("observed_at", True), ("phase", "ROLLING_BACK"), ("backups_paused", 1),
    ("version", True), ("readiness_run_id", 0), ("readiness_run_attempt", True),
    ("current_attempt_sha256", "e" * 64), ("extra", "not-public"),
])
def test_ambiguous_records_never_escape(site, field, value):
    site.replace({**site.receipt, field: value})
    data = site.get()
    assert data["app_only_release"] is None and "not-public" not in json.dumps(data)


def test_bounded_strict_json_and_expiry_without_new_writes(site, monkeypatch):
    raw = json.dumps(site.receipt).encode()
    for body in (b"", b"{", b"[]", b"\xff", b'{"version":1,' + raw[1:],
                 raw.ljust(handoff.LIMIT + 1), b"[" * 1100 + b"]" * 1100):
        site.replace(body)
        assert site.get()["app_only_release"] is None
    site.replace(raw.ljust(handoff.LIMIT))
    assert site.get()["app_only_release"] == site.receipt
    monkeypatch.setattr(handoff.time, "time", lambda: NOW + 61)
    assert site.get()["app_only_release"] is None


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo", "owner", "writable", "replaced"])
def test_untrusted_or_changed_publication_withheld(site, monkeypatch, kind):
    site.replace(site.receipt)
    other = site.entry.with_name("other")
    if kind == "symlink":
        site.entry.rename(other)
        site.entry.symlink_to(other)
    elif kind == "hardlink":
        os.link(site.entry, other)
    elif kind == "fifo":
        site.entry.unlink()
        os.mkfifo(site.entry)
    elif kind == "owner":
        monkeypatch.setattr(handoff, "OWNER_UID", os.getuid() + 1)
    elif kind == "writable":
        monkeypatch.setattr(handoff, "_readonly", NATIVE_READONLY)
    else:
        original = handoff._unique

        def revoke_during_parse(pairs):
            site.replace(REVOKED)
            return original(pairs)

        monkeypatch.setattr(handoff, "_unique", revoke_during_parse)
    assert site.get()["app_only_release"] is None
