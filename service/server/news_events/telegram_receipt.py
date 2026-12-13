"""Pure classification of one canonical Telegram sendMessage response.

No I/O or dispatch policy. Pass the numeric destination frozen for the POST,
not freshly read settings. An unknown outcome is never evidence for a retry.
"""
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Outcome:
    kind: Literal["ack", "rejected", "rate_limited", "unknown"]
    message_id: int | None = None
    retry_after: int | None = None


UNKNOWN = Outcome("unknown")
MAX_RETRY_AFTER = 24 * 60 * 60  # Longer delays require review; never clip down.


def _matches_destination(message: dict, chat_id: int, thread_id: int | None) -> bool:
    chat = message.get("chat")
    if type(chat) is not dict or type(chat.get("id")) is not int or chat["id"] != chat_id:
        return False
    if "direct_messages_topic" in message:
        return False  # Not a message_thread_id destination.
    if thread_id is None:
        # Never guess that a returned ID (including 1) means the default topic.
        # Forum messages without a verifiable topic are ambiguous too.
        return ("message_thread_id" not in message
                and message.get("is_topic_message", False) is False
                and chat.get("is_forum", False) is False)
    return (type(message.get("message_thread_id")) is int
            and message["message_thread_id"] == thread_id
            and message.get("is_topic_message", True) is True
            and chat.get("is_forum", True) is True)


def classify(status: object, body: object, *, chat_id: int, thread_id: int | None) -> Outcome:
    """Classify a decoded response. Use UNKNOWN for missing/undecodable responses.

    Only an explicit, bounded rate-limit rejection supplies a retry delay.
    Scheduling, attempt ownership and durable completion are separate concerns.
    """
    if type(status) is not int or type(body) is not dict:
        return UNKNOWN
    if type(chat_id) is not int or chat_id == 0:
        return UNKNOWN
    if thread_id is not None and (type(thread_id) is not int or thread_id <= 0):
        return UNKNOWN

    if status == 200 and body.get("ok") is True:
        message = body.get("result")
        if type(message) is not dict or "error_code" in body or "parameters" in body:
            return UNKNOWN
        mid = message.get("message_id")
        if type(mid) is not int or mid <= 0 or not _matches_destination(message, chat_id, thread_id):
            return UNKNOWN
        return Outcome("ack", message_id=mid)

    code = body.get("error_code")
    if body.get("ok") is not False or "result" in body or type(code) is not int or code != status:
        return UNKNOWN
    if status in {400, 401, 403, 404}:
        return Outcome("rejected")
    if status == 429:
        params = body.get("parameters")
        if type(params) is dict and set(params) == {"retry_after"}:
            delay = params["retry_after"]
            if type(delay) is int and 0 < delay <= MAX_RETRY_AFTER:
                return Outcome("rate_limited", retry_after=delay)
    return UNKNOWN
