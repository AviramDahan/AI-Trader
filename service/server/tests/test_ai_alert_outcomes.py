import sys,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from unittest.mock import Mock,MagicMock
import pytest
import requests
import ai_provider,ai_operations,retry_policy

@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setenv('AI_TRADER_CLOUD','true')
    monkeypatch.setenv('OPENROUTER_API_KEY','test-only')
    monkeypatch.setenv('OPENROUTER_NEWS_MODEL','unchanged-test-model')
    monkeypatch.setattr('ai_budget.check',lambda:None)
    monkeypatch.setattr('ai_budget.acquire_request_slot',lambda:None)
    monkeypatch.setattr(ai_provider.time,'sleep',lambda _:None)
    db=MagicMock()
    monkeypatch.setattr('database.get_db_connection',lambda:db)
    alert=Mock();monkeypatch.setattr(ai_operations,'enqueue',alert)
    return alert,db

def response(content,finish='stop'):
    result=Mock()
    result.json.return_value={'choices':[{'message':{'content':content},'finish_reason':finish}],
                              'usage':{'cost':.001,'prompt_tokens':10,'completion_tokens':5}}
    return result

def test_repaired_json_records_both_attempts_without_failure_alert(provider,monkeypatch):
    alert,db=provider
    post=Mock(side_effect=[response('bad SECRET'),response('{"ok":true}')])
    monkeypatch.setattr(ai_provider.requests,'post',post)
    assert ai_provider.json_completion('test',{})=={'ok':True}
    alert.assert_not_called()
    calls=db.__enter__.return_value.execute.call_args_list
    assert len(calls)==2
    assert calls[0].args[1][1]=='news_analysis'
    assert calls[1].args[1][1]=='retry_repair'
    assert 'invalid_json' in calls[0].args[1][11]
    assert 'SECRET' not in calls[0].args[1][11]

def test_terminal_news_schema_failure_is_retained_without_article_alert(provider,monkeypatch):
    alert,db=provider
    monkeypatch.setattr(ai_provider.requests,'post',Mock(return_value=response('bad SECRET')))
    with pytest.raises(ValueError,match='invalid_json'):ai_provider.json_completion('test',{})
    alert.assert_not_called()
    calls = db.__enter__.return_value.execute.call_args_list
    assert len(calls) == 2
    assert all('invalid_json' in call.args[1][11] and 'SECRET' not in call.args[1][11] for call in calls)

def test_truncation_reason_and_single_retry_are_retained(provider,monkeypatch):
    alert,db=provider
    post=Mock(return_value=response('{}','length'))
    monkeypatch.setattr(ai_provider.requests,'post',post)
    with pytest.raises(ValueError,match='ai_output_truncated'):ai_provider.json_completion('test',{})
    assert post.call_count==2
    alert.assert_not_called()
    calls = db.__enter__.return_value.execute.call_args_list
    assert [call.args[1][1] for call in calls] == ['news_analysis', 'retry_repair']
    assert all('ai_output_truncated' in call.args[1][11] for call in calls)

def test_timeout_recovery_no_active_error(provider,monkeypatch):
    alert,_=provider
    monkeypatch.setattr(ai_provider.requests,'post',Mock(side_effect=[requests.Timeout(),response('{}')]))
    assert ai_provider.json_completion('test',{})=={}
    alert.assert_not_called()

def test_schema_metadata_does_not_leak_instance():
    import jsonschema
    try:jsonschema.validate({'secret':'PRIVATE'},{'type':'object','additionalProperties':False})
    except jsonschema.ValidationError as exc:
        detail=retry_policy.validation_detail(exc)
        assert 'PRIVATE' not in detail and 'secret' not in detail
        assert json.loads(detail)['validator']=='additionalProperties'

def test_alert_sanitizes_untrusted_fields():
    assert retry_policy.alert_failure_detail('{"reason":"PRIVATE","http_status":429,"body":"SECRET"}')=='{"http_status": 429}'


def test_canonical_defers_alert_but_records_failed_attempt_and_cost(provider,monkeypatch):
    from news_events.call_context import CURRENT
    alert,db=provider
    monkeypatch.setattr(ai_provider.requests,'post',Mock(return_value=response('SECRET bad JSON')))
    token=CURRENT.set(dict(event_id='test',version='v',stage='quality_review',final_alert_owner=True))
    try:
        with pytest.raises(ValueError,match='invalid_json'):
            ai_provider.json_completion('test',{},max_attempts=1)
    finally:CURRENT.reset(token)
    alert.assert_not_called()
    calls=db.__enter__.return_value.execute.call_args_list
    assert len(calls)==2 # cost row plus canonical call link, no notification.
    assert calls[0].args[1][7]==.001
    assert calls[0].args[1][10]==0


def test_final_message_distinguishes_recovery_rejection_and_terminal():
    from news_events.admin_outcome import message
    calls=[dict(stage='quality_review',success=False,failure_reason='invalid_json'),
           dict(stage='schema_repair:quality_review',success=True)]
    assert 'התאוששות' in message('done',None,calls)
    rejected=message('failed','news_quality_rejected:faithful,no_unsupported_claims',calls)
    assert 'תיקון הפורמט הצליח' in rejected and 'נדחתה' in rejected
    assert 'הידיעה לא פורסמה' in rejected
    calls[-1].update(success=False,failure_reason='invalid_json')
    assert 'כשל סופי' in message('failed','completion_failed',calls)
    unsafe=message('failed','SECRET',[dict(stage='SECRET',success=False,failure_reason='SECRET')])
    assert 'SECRET' not in unsafe


@pytest.mark.parametrize("usage,expected", [
    (["malformed"], (None, None, None, None)),
    ({"prompt_tokens": 0, "completion_tokens": 3.0, "cost": 0,
      "completion_tokens_details": {"reasoning_tokens": 1}}, (0, 3, 1, 0)),
    ({"prompt_tokens": 2**63, "completion_tokens": 1, "cost": 10**400},
     (None, 1, None, None)),
    ({"prompt_tokens": 8, "completion_tokens": 3, "completion_tokens_details": "bad",
      "cost": .002}, (8, 3, None, .002)),
    ({"prompt_tokens": True, "completion_tokens": -3,
      "completion_tokens_details": {"reasoning_tokens": float("inf")}, "cost": "not-cost"},
     (None, None, None, None)),
])
def test_malformed_usage_cannot_hide_valid_completion(provider, monkeypatch, usage, expected):
    alert, db = provider
    reply = response('{"ok":true}')
    reply.json.return_value.update(usage=usage, id="fixture-id")
    post = Mock(return_value=reply)
    monkeypatch.setattr(ai_provider.requests, "post", post)
    sink = {}
    assert ai_provider.json_completion("test", {}, max_attempts=1, usage_sink=sink) == {"ok": True}
    post.assert_called_once()
    alert.assert_not_called()
    keys = ("input_tokens", "output_tokens", "reasoning_tokens", "cost")
    assert tuple(sink[k] for k in keys) == expected
    assert sink["request_id"] == "fixture-id"
    args = db.__enter__.return_value.execute.call_args.args[1]
    assert args[4:8] == expected and args[12] == "fixture-id"


def test_malformed_usage_cannot_mask_original_schema_failure(provider, monkeypatch):
    alert, db = provider
    reply = response("not JSON")
    reply.json.return_value.update(usage=["malformed"], id={"invalid": "id"})
    post = Mock(return_value=reply)
    monkeypatch.setattr(ai_provider.requests, "post", post)
    sink = {}
    with pytest.raises(ValueError, match="invalid_json"):
        ai_provider.json_completion("test", {}, max_attempts=1, usage_sink=sink)
    post.assert_called_once()
    alert.assert_not_called()
    args = db.__enter__.return_value.execute.call_args.args[1]
    assert args[4:8] == (None, None, None, None) and args[12] is None
    assert "invalid_json" in args[11] and sink["request_id"] is None
