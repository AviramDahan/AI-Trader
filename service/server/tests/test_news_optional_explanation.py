import pytest
from unittest.mock import Mock

from ai_routing import LocalUnavailable
import news_quality as quality
import scanner_engine
from test_news_stage_resume import cache


def unavailable(completion=True):
    error = LocalUnavailable("offline", reason="local_transport_failed")
    error.local_completion_503 = completion
    return error


@pytest.fixture
def story(monkeypatch):
    monkeypatch.setattr(quality, "unvetoed_public_flow", lambda: True)
    monkeypatch.setattr(quality, "_public_duplicate", Mock(return_value=17))
    return dict(id=42, scope="market", title="Cedar opens a new factory in Canada")


def draft():
    return dict(title_he="סידר פותחת מפעל חדש בקנדה", summary_he="")


def test_optional_outage_keeps_translation_and_duplicate_check(monkeypatch, story):
    model = Mock(side_effect=[draft(), unavailable()])
    monkeypatch.setattr(scanner_engine, "_ollama_json", model)
    result = quality.translate_public_news(story, explain=True)
    assert result["interpretation_he"] == ""
    assert result["title_he"] == draft()["title_he"]
    assert result["duplicate_of"] == 17
    assert model.call_count == 2


@pytest.mark.parametrize("responses", [[unavailable()], [draft(), unavailable(False)],
                                       [draft(), ValueError("invalid")]])
def test_required_translation_and_other_errors_still_fail(monkeypatch, story, responses):
    monkeypatch.setattr(scanner_engine, "_ollama_json", Mock(side_effect=responses))
    with pytest.raises(type(responses[-1])):
        quality.translate_public_news(story, explain=True)
    quality._public_duplicate.assert_not_called()


def test_dedup_outage_still_blocks(monkeypatch, story):
    monkeypatch.setattr(scanner_engine, "_ollama_json", Mock(side_effect=[draft(), unavailable()]))
    quality._public_duplicate.side_effect = unavailable()
    with pytest.raises(LocalUnavailable):
        quality.translate_public_news(story, explain=True)
    quality._public_duplicate.assert_called_once()


def test_restart_does_not_repeat_unavailable_annotation(monkeypatch, story, cache):
    from news_call_context import article

    model = Mock(side_effect=[draft(), unavailable()])
    monkeypatch.setattr(scanner_engine, "_ollama_json", model)
    quality._public_duplicate.side_effect = [unavailable(), 17]
    with article(42, "v1", ""), pytest.raises(LocalUnavailable):
        quality.translate_public_news(story, explain=True)
    with article(42, "v1", ""):
        result = quality.translate_public_news(story, explain=True)
    assert result["duplicate_of"] == 17 and result["interpretation_he"] == ""
    assert quality._public_duplicate.call_count == 2
    assert model.call_count == 2
