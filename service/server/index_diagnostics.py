"""Bounded diagnostics for an index refresh. Never retain a response or error text."""
from contextlib import contextmanager
from time import monotonic

import requests


def _failure(exc):
    for kind, label in (
        (requests.ConnectTimeout, "connect_timeout"),
        (requests.ReadTimeout, "read_timeout"),
        ((requests.Timeout, TimeoutError), "timeout"),
        (requests.exceptions.SSLError, "tls"),
        (requests.ConnectionError, "connection"),
        (requests.HTTPError, "http"),
        (requests.RequestException, "request"),
        (OSError, "io"),
        ((ValueError, KeyError, TypeError, AttributeError), "invalid_data"),
        (RuntimeError, "incomplete"),
    ):
        if isinstance(exc, kind):
            return label
    return "other"


def record_status(step, response):
    code = getattr(response, "status_code", None)
    if type(code) is int and 100 <= code <= 599:
        step["http"] = code


@contextmanager
def observe(steps, source, stage):
    started = monotonic()
    step = steps[source] = {"stage": stage}
    try:
        yield step
    except Exception as exc:
        if isinstance(exc, requests.RequestException):
            record_status(step, exc.response)
        step.update(outcome="failed", error=_failure(exc))
        raise
    else:
        step.setdefault("outcome", "ok")
    finally:
        step["elapsed_ms"] = int((monotonic() - started) * 1000)
