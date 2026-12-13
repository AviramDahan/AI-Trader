"""Synthetic decoded responses only. No credentials, transport or database."""
import pytest

from news_events.telegram_receipt import Outcome, UNKNOWN, classify


def reply(**fields):
    message = {"chat": {"id": -100123}, "message_id": 91, **fields}
    return {"ok": True, "result": message}


def check(body, status=200, *, chat=-100123, thread=None):
    return classify(status, body, chat_id=chat, thread_id=thread)


def test_ack_keeps_only_message_id_for_a_confirmed_destination():
    assert check(reply(text="not retained")) == Outcome("ack", message_id=91)
    topic = reply(chat={"id": -100123, "is_forum": True},
                  is_topic_message=True, message_thread_id=22)
    assert check(topic, thread=22) == Outcome("ack", message_id=91)
    assert check(reply(message_thread_id=22), thread=22) == Outcome("ack", message_id=91)


@pytest.mark.parametrize("body,thread", [
    (reply(), 22),
    (reply(), 1),
    (reply(message_thread_id=1), None),
    (reply(message_thread_id=22), None),
    (reply(message_thread_id=None), None),
    (reply(is_topic_message=True), None),
    (reply(chat={"id": -100123, "is_forum": True}), None),
    (reply(direct_messages_topic={"topic_id": 22}), 22),
    (reply(message_thread_id=23), 22),
    (reply(message_thread_id="22"), 22),
    (reply(message_thread_id=22.0), 22),
    (reply(message_thread_id=True), 1),
    (reply(message_thread_id=22, is_topic_message=False), 22),
    (reply(message_thread_id=22, chat={"id": -100123, "is_forum": False}), 22),
])
def test_no_assumed_general_topic_or_ambiguous_destination(body, thread):
    assert check(body, thread=thread) == UNKNOWN


@pytest.mark.parametrize("chat", [None, {}, {"id": "-100123"}, {"id": -100123.0}, {"id": -100124}])
def test_wrong_or_malformed_chat(chat):
    assert check(reply(chat=chat)) == UNKNOWN


@pytest.mark.parametrize("chat,thread", [
    (True, None), (0, None), ("-100123", None), (-100123, True),
    (-100123, 0), (-100123, -1), (-100123, "22"),
])
def test_invalid_expected_destination(chat, thread):
    assert check(reply(), chat=chat, thread=thread) == UNKNOWN


@pytest.mark.parametrize("mid", [None, 0, -1, True, False, "91", 91.0, [], {}])
def test_message_id_must_be_a_positive_integer(mid):
    assert check(reply(message_id=mid)) == UNKNOWN


@pytest.mark.parametrize("body", [
    None, [], "sent", {}, {"ok": True}, {"ok": True, "result": []},
    {"ok": True, "result": {"chat": {"id": -100123}}},
    {**reply(), "ok": 1}, {**reply(), "ok": False},
    {**reply(), "error_code": 429}, {**reply(), "parameters": {"retry_after": 5}},
])
def test_missing_malformed_or_contradictory_ack(body):
    assert check(body) == UNKNOWN


@pytest.mark.parametrize("status", [None, "200", 200.0, 201, 302, 400, 429, 503])
def test_success_body_cannot_override_http_status(status):
    assert check(reply(), status) == UNKNOWN


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_matching_terminal_rejection_never_retains_description(status):
    body = {"ok": False, "error_code": status, "description": "not retained"}
    assert check(body, status) == Outcome("rejected")


def limited(delay):
    return {"ok": False, "error_code": 429, "parameters": {"retry_after": delay}}


@pytest.mark.parametrize("delay", [1, 60, 86400])
def test_explicit_rate_limit_carries_minimum_delay(delay):
    assert check(limited(delay), 429) == Outcome("rate_limited", retry_after=delay)


@pytest.mark.parametrize("delay", [None, 0, -1, True, "60", 60.0, 86401, {}, []])
def test_invalid_or_unbounded_delay_is_not_shortened(delay):
    assert check(limited(delay), 429) == UNKNOWN


@pytest.mark.parametrize("status,body", [
    (503, {"ok": False, "error_code": 503}),
    (408, {"ok": False, "error_code": 408}),
    (400, {"ok": False, "error_code": 403}),
    (429, None), (429, {"ok": False, "error_code": 429}),
    (429, {**limited(3), "ok": 0}), (429, {**limited(3), "error_code": 429.0}),
    (429, {**limited(3), "result": None}), (429, {**limited(3), "parameters": []}),
    (429, {**limited(3), "parameters": {"retry_after": 3, "migrate_to_chat_id": -1}}),
    (200, limited(3)), (503, limited(3)),
])
def test_ambiguous_errors_are_never_retry_evidence(status, body):
    assert check(body, status) == UNKNOWN
