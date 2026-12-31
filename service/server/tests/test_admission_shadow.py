import json
import pytest

from admission_shadow import Sample, compare, replay


# Synthetic macro fixtures. No retained row IDs, message bodies or timestamps.
EXAMPLES = [
    Sample(str(key), 'fixture', source, observed_reason='material_change_not_established')
    for key, source in [
        (29, 'Secured overnight financing rate 3.71% March 8th vs 3.71% March 4th|FJ'),
        (59, 'US REDBOOK YOY ACTUAL 8.2% (FORECAST , PREVIOUS 9.5%) $MACRO|FJ'),
        (61, 'US HOUSE PRICE INDEX MOM ACTUAL -0.7% (FORECAST 0.1%, PREVIOUS 0.0%) $MACRO|FJ'),
        (62, 'US CASESHILLER 20 YOY ACTUAL 2.05% (FORECAST 2.4%, PREVIOUS 2.6%) $MACRO|FJ'),
        (63, 'US HOUSE PRICE INDEX YOY ACTUAL 1.8% (FORECAST -, PREVIOUS 2.5%) $MACRO|FJ'),
        (320, 'Treasury WI 7y yield 3.770% before the $38 billion auction|FJ'),
        (323, 'US 7-YEAR HIGH YIELD ACTUAL 4.345% (FORECAST -, PREVIOUS 4.210%) $MACRO|FJ'),
        (324, 'US 7-YEAR BID-TO-COVER ACTUAL 2.3 (FORECAST -, PREVIOUS 2.210) $MACRO|FJ'),
    ]
]
# Names are test mappings. The original watchlist snapshot is unavailable.
WATCH = (('ABC', 'Alpha'), ('GLD', 'Golden Labs'), ('BX', 'Blue'))
WIRE = 'Alpha cloud customers are evaluating Golden Labs and Blue as alternatives - sources.'


def fixture(title, **kw):
    return Sample('test', 'fixture', title, **kw)


def test_measured_replay(capsys):
    report = replay(EXAMPLES)
    stats = report['fixture']
    assert stats['rows'] == 8
    assert stats['baseline'] == 0 and stats['reason_drift'] == 0, report
    assert stats['additions'] == 6, report
    with capsys.disabled():
        print(json.dumps(report, sort_keys=True))


@pytest.mark.parametrize('title', [
    'UK RETAIL SALES MOM ACTUAL -0.2% (FORECAST +0.3%, PREVIOUS 0.4%)',
    'Canada 10-Year High Yield Actual 3.9% (Forecast -, Previous 3.7%)',
    'Japan 6-month Bid to Cover Actual 2.04 (Forecast 2.1, Previous 2.0)',
    'France industrial production YoY actual 0% (est. -1%, prev. 2%)',
])
def test_result(title):
    result = compare(fixture(title))
    assert result['candidate'], result


@pytest.mark.parametrize('title', [
    'UK RETAIL SALES MOM ACTUAL 2% (FORECAST 2%, PREVIOUS 2%)',
    'UK RETAIL SALES MOM ACTUAL 2 (FORECAST 3%, PREVIOUS 2%)',
    'Bright Retail Sales MOM ACTUAL 2% (FORECAST 3%, PREVIOUS 1%)',
    'Company 7-year high yield actual 3% (forecast -, previous 2%)',
    'US 5-year bid-to-cover actual 2% (forecast -, previous 3%)',
    'US 5-year bid-to-cover actual 0 (forecast -, previous 3)',
    'US 5-year high yield forecast 2.4% ahead of auction',
    'US 5-year high yield actual 2.4% (forecast -, previous 2%) correction pending',
    'Why could Synthetic stock double this year?',
    'Morgan Example raises Synthetic price target from $100 to $130',
])
def test_no_new_admission(title):
    result = compare(fixture(title))
    assert result['candidate'] == result['baseline'], result


@pytest.mark.parametrize('title,allow', [
    (WIRE, True),
    ('Nvidia chip customers increasingly willing to discuss Google and Advanced Micro Devices as alternatives - Source. $NVDA $AMD $GOOGL', True),
    (WIRE.replace('Blue', 'Unknown'), False), (WIRE.replace('Blue', 'Alpha'), False),
    (WIRE.replace('are evaluating', 'may evaluate'), False), (WIRE.split(' -')[0], False),
    (WIRE.replace('are evaluating', 'are not evaluating'), False),
])
def test_roles(title, allow):
    watched = WATCH + (('NVDA', 'Nvidia'), ('GOOGL', 'Google'), ('AMD', 'Advanced Micro Devices'))
    result = compare(fixture(title, topic='watchlist_news', watched=watched,
                             product='cloud' if title.startswith('Alpha') else 'chip'))
    assert (result['candidate'] and not result['baseline']) is allow, result


def test_no_override_or_label_leakage():
    example = fixture('US 3-year high yield actual 4% (forecast -, previous 3%)')
    held = compare(fixture(example.title, excerpt='The numbers were withdrawn.'))
    assert held['candidate'] == held['baseline']
    report = replay([example, EXAMPLES[0]], {'test': False})
    assert report['fixture']['candidate_label_counts'] == {'fp': 1}
    assert len(report)==1
    with pytest.raises(ValueError):
        replay([example, example])


@pytest.mark.parametrize('index,expected', [
    (1, ('8.2', '%', None, '9.5')),
    (2, ('-0.7', '%', '0.1', '0.0')),
    (6, ('4.345', '%', None, '4.210')),
    (7, ('2.3', '', None, '2.210')),
])
def test_evidence_preserves_precision_and_missing_forecasts(index, expected):
    details = compare(EXAMPLES[index])['evidence']
    assert tuple(details[k] for k in ('actual', 'unit', 'estimate', 'previous')) == expected


def test_no_unverified_product_or_extra_party():
    for title in (WIRE, WIRE.replace('cloud', 'former'), WIRE.replace('cloud', 'denies')):
        result = compare(fixture(title, watched=WATCH, topic='watchlist_news'))
        assert not result['candidate']
    for watched, tags in ((WATCH, ' $UNKNOWN'), (WATCH + (('OTH', 'Blue'),), '')):
        result = compare(fixture(WIRE + tags, watched=watched, topic='watchlist_news', product='cloud'))
        assert not result['candidate']


def test_existing_direct_and_specialist_preserved():
    for title, expected in [('Federal Reserve cuts rates by 25 basis points', 'direct'),
                            ('Morgan Example raises Synthetic price target from $100 to $130', 'specialist')]:
        result = compare(fixture(title))
        assert result['disposition'] == expected
        assert result['candidate'] == result['baseline']
        assert result['reason'] == result['baseline_reason']


def test_context_and_baseline_drift_remain_reviewable():
    imbalance = Sample('basket', 'fixture', '❗ MOO IMBALANCE',
                       '❗ MOO IMBALANCE\nS&P 500: -18.2 MLN\nNASDAQ 100: -9.3 MLN\n'
                       'DOW 30: 11.1 MLN\nMAG 7: 5.1 MLN $MACRO|FJ',
                       observed_reason='material_change_not_established')
    assert compare(imbalance)['reason'] == 'requires_context_review'
    drift = fixture(EXAMPLES[1].title, observed_reason='other_reason')
    assert replay([drift])['fixture']['reason_drift'] == 1
    assert not compare(drift)['candidate']


@pytest.mark.parametrize('key,watch,source,action', [
    ('first', (('LAB', 'River Labs'), ('CST', 'Coast')),
     'River Labs customers are testing Coast as an alternative - sources.', 'testing'),
    ('second', (('LAB', 'River Labs'), ('BAY', 'Bay'), ('CST', 'Coast')),
     'Bay customers considering Coast and River Labs as alternatives - source.', 'considering'),
])
def test_cross_company_evidence_not_an_order(key, watch, source, action):
    result = compare(Sample(key, 'fixture', source, topic='watchlist_news', watched=watch))
    assert result['reason'] == 'attributed_competitive_interest', result
    assert result['evidence']['action'] == action
