from datetime import datetime, timezone
import pytest
from shadow_claims import observations
from event_shadow import proposals
from shadow_batch import Input, Sample
from news_hourly_digest import _route
from news_quality import public_headline_complete

PAGE = """EMBARGOED UNTIL 8:30 A.M. (Eastern) Wednesday, July 1, 2026
UNEMPLOYMENT INSURANCE WEEKLY CLAIMS SEASONALLY ADJUSTED DATA
In the week ending June 27, the advance figure for seasonally adjusted initial claims was
223,000, an increase of 2,000 from the previous week's revised level.
The previous week's level was revised up by 1,000 from 220,000 to 221,000.
The advance number for seasonally adjusted insured unemployment during the week ending June 20
was 1,700,000, a decrease of 1,000 from the previous week's unrevised level of 1,701,000."""
NOW = datetime(2026, 7, 1, 12, 31, tzinfo=timezone.utc)


def extract(text=PAGE, now=NOW):
    return observations(text, NOW.date(), now, 'b'*64, 'https://www.dol.gov/ui/data.pdf')


@pytest.mark.parametrize('old,new', [
    ('Wednesday', 'Thursday'), ('June 27', 'June 20'), ('June 20', 'June 13'),
    ('8:30', '9:30'), ('221,000', '222,000'), ('seasonally adjusted', 'unadjusted'),
    ('July 1', 'June 24'), ('223,000', '230,000'), ('DATA', 'DATA '+PAGE),
])
def test_refuse_inconsistent_document(old, new):
    with pytest.raises(ValueError):
        extract(PAGE.replace(old, new))


def test_boundary():
    with pytest.raises(ValueError):
        extract(now=NOW.replace(minute=29))
    assert not extract(now=NOW.replace(minute=32))[1]
    facts, rows = extract()
    assert facts['initial']['revised_from'] == 220000
    assert facts['continuing']['week'] == '2026-06-20'
    assert rows[0].sample.published == '2026-07-01T12:30:00+00:00'


@pytest.mark.parametrize('conflict',[False,True])
def test_wire_overlap(conflict):
    _, rows = extract()
    prior = '222K' if conflict else '221K'
    for i, title in enumerate((
        f'US INITIAL JOBLESS CLAIMS ACTUAL 223K (FORECAST 200K, PREVIOUS {prior}) $MACRO|FJ',
        'US CONTINUED JOBLESS CLAIMS ACTUAL 1.7M (FORECAST 1.71M, PREVIOUS 1.701M) $MACRO|FJ',
    )):
        rows.append(Input(Sample(str(i), 'fixture', title, published=NOW.isoformat()), NOW.isoformat()))
    for batch in (rows, rows[::-1]):
        results, reasons = proposals(batch, cutoff='2026-07-01T12:20:00Z', as_of=NOW.isoformat())
        assert len(results) == 2-int(conflict), reasons
        assert all(r['topic']=='macro_news' and r['forecast'] is None and len(r['sources'])==2
                   for r in results.values())
        if conflict:
            assert 'conflicting_event' in reasons.values()


@pytest.mark.parametrize('title', [
    "Xi says China's GDP is expected to grow about 4.6% in 2026",
    "China's Xi says GDP expected to reach $22.2 trillion, with growth of 4.6%",
    "Brazil's president expects GDP growth of 4.6% in 2027",
    "Canada projects real GDP growth of 4.6%",
    "Australia’s GDP growth is expected to reach 4.6%",
    "India’s GDP growth is expected to be around 4.6% in 2026",
])
def test_output(monkeypatch, title):
    monkeypatch.setattr('news_macro_routing.enabled', lambda: True)
    assert _route({'title': title}, 'market_news', title) == 'macro_news'
    assert not public_headline_complete(title, 'הנשיא צופה 4.6% צמיחת תמ')
    assert not public_headline_complete(title, 'תחזית הצמיחה היא 6%')
    assert public_headline_complete(title, 'תחזית צמיחת התמ״ג היא 4.6%')


@pytest.mark.parametrize('title', ['Brazil bank expects sales growth of 5% as GDP slows',
                                   'Analysts see software shares up 5% on GDP report'])
def test_equity(monkeypatch, title):
    monkeypatch.setattr('news_macro_routing.enabled', lambda: True)
    assert _route({'title': title}, 'market_news', title) == 'market_news'


def test_rolling_cutoff_does_not_reset_receipts():
    _, rows = extract()
    first, _ = proposals(rows, cutoff='2026-07-01T12:29:30Z', as_of=NOW.isoformat())
    assert len(first) == 2
    for day in ('01', '08'):
        stamp = f'2026-07-{day}T12:31:00Z'
        line = 'US INITIAL JOBLESS CLAIMS ACTUAL 223K (FORECAST 200K, PREVIOUS 221K) $MACRO|FJ'
        wire = Input(Sample('w', 'fixture', line, published=stamp), stamp)
        next_batch, _ = proposals([wire], cutoff=f'2026-07-{day}T12:29:40Z',
                                  as_of=f'2026-07-{day}T12:31:10Z', receipts=first)
        assert len(next_batch) == int(day == '08')
