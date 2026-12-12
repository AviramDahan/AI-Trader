import pytest
from unittest.mock import Mock

import news_quality as q
import scanner_engine
from ai_routing import LocalUnavailable
from news_call_context import article
from test_news_single_pass import public
from test_news_stage_resume import cache


def draft(headline):
    return dict(title_he=headline, summary_he='', interpretation_he='')


def test_repair_resumes_after_transport_failure(cache, public, monkeypatch):
    bad = draft('English only')
    good = draft('סידר חתמה על הסכם אספקה חדש')
    model = Mock(side_effect=[bad, LocalUnavailable('offline'), good])
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    with article(1, 'v1', ''), pytest.raises(LocalUnavailable):
        q.translate_public_news(public, explain=True)
    with article(1, 'v1', ''):
        result = q.translate_public_news(public, explain=True)
    assert result['title_he'] == good['title_he']
    assert model.call_count == 3
    for attempt in model.call_args_list[1:]:
        payload = attempt.args[1]
        assert payload['previous_draft'] == bad and 'no Hebrew' in payload['editor_feedback']
        assert payload['source']['title'] == public['title']


def test_two_rejected_drafts_are_terminal_for_the_source_version(cache, public, monkeypatch):
    model = Mock(side_effect=[draft('wrong'), draft('again'), draft('החברה עדכנה את ההסכם')])
    monkeypatch.setattr(scanner_engine, '_ollama_json', model)
    for _ in range(2):
        with article(1, 'v1', ''), pytest.raises(ValueError, match='news_quality_rejected:public_translation_repair_exhausted'):
            q.translate_public_news(public, explain=True)
    assert model.call_count == 2
    with article(1, 'v2', ''):
        assert q.translate_public_news(dict(public,title=public['title'].replace('50','60')),explain=True)['title_he']
    assert model.call_count == 3


def test_feedback_supplies_failed_forecast_value():
    feedback = q._public_translation_feedback('news_public_translation_incomplete',
        {'title':'SNB sees 2026 Swiss GDP growth at 1.7% (previously 1.5-2.0%)'},
        draft('הבנק צופה צמיחה בשווייץ'))
    assert '1.7%' in feedback
