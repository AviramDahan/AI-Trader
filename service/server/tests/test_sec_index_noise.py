import json

from news_public_noise import public_noise_reason


def test_periodic_filing_index_is_not_a_company_result():
    title = '10-Q - EXAMPLE INDUSTRIES (0000056873) (Filer)'
    meta = 'Filed: 2026-12-11 AccNo: 0001104659-26-136547 Size: 8 MB'

    def reason(title, retained, **changes):
        item = dict(provider='sec_edgar', source_kind='filing_metadata', title=title,
                    source_facts_json=json.dumps({'source_excerpt': retained}))
        return public_noise_reason({**item, **changes})

    for form in ('10-Q', 'ARS', 'DEF 14A', 'DEFA14A'):
        assert reason(title.replace('10-Q', form), meta) == 'public_news_sec_index_only'
    assert reason(title, meta + ' Revenue increased 9% to $10 million.') is None
    assert reason(title, meta, source_excerpt='Revenue increased 9%.') is None
    assert reason(title + ' Revenue increased 9%', meta) is None
    assert reason(title.replace('10-Q', '8-K/A'), meta) is None
    assert reason(title, meta, provider='other') is None
