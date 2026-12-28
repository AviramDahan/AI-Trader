from unittest.mock import Mock

import pytest
import requests

import news_pipeline
import sec_intelligence as sec
import stock_scanner
from test_news_editorial_resilience import NOW, news
from test_sec_intelligence import isolated


@pytest.mark.parametrize('stage', ['index_membership', 'issuer_mapping', 'operator_identity'])
def test_timeout_is_redacted_and_not_retried(isolated, news, monkeypatch, caplog, stage):
    timeout = requests.ReadTimeout('private endpoint and contact')
    failing = Mock(side_effect=timeout)
    monkeypatch.setattr(stock_scanner, 'load_universe', failing if stage == 'index_membership' else lambda: {})
    monkeypatch.setattr(sec, '_user_agent', failing if stage == 'operator_identity' else lambda: 'fixture')
    monkeypatch.setattr(news_pipeline, '_sec_ticker_map', failing if stage == 'issuer_mapping' else Mock())
    with pytest.raises(requests.ReadTimeout) as raised:
        sec.discover_cycle(NOW)
    assert raised.value is timeout
    failing.assert_called_once()
    assert f'stage={stage} failure=timeout' in caplog.text
    assert 'private endpoint' not in caplog.text


@pytest.mark.parametrize('code', [403, 429, 503])
def test_http_diagnostic(code, caplog):
    response = requests.Response()
    response.status_code = code
    with pytest.raises(requests.HTTPError):
        sec._discovery_read('issuer_mapping', Mock(side_effect=requests.HTTPError('sensitive', response=response)))
    assert f'failure=http_{code}' in caplog.text and 'sensitive' not in caplog.text
