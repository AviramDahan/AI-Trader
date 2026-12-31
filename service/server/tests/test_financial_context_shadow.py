"""Reconstructed headline shapes; credits, timestamps and controls are fixtures."""
import pytest
from test_event_shadow import item, run
from shadow_context import context_evidence
from admission_shadow import compare

RULE = 'President Rivera signs a law regulating digital asset markets in Estonia'
HIT = "Leading Canadian bank 'Cedar Trust' hit by a cyberattack"
CREDIT = 'https://example.test/source'


@pytest.mark.parametrize('title,actor', [
    ('JUST IN: President Zelensky officially signs law regulating crypto market in Ukraine.', 'Zelensky'),
    ("JUST IN: Major Australian wealth management firm 'Praemium' hit by cyberattack.", 'Praemium'),
    (RULE, 'Rivera'), (HIT, 'Cedar Trust'),
    ('Prime Minister Patel signs law restricting foreign exchange trading in Nepal', 'Patel'),
    ('Major Japanese brokerage “Orbit Capital” hit by ransomware attack', 'Orbit Capital'),
])
def test_named_financial_event(title,actor):
    r = item('x', title, CREDIT)
    assert context_evidence(r.sample)[1]['actor'] == actor
    assert compare(r.sample)['reason'] == 'requires_context_review'
    picks, _ = run(r)
    assert len(picks) == 1
    assert not run(r, receipts=picks)[0]


@pytest.mark.parametrize('title', [
    RULE.replace('Estonia','New Orbit'), RULE.replace('signs','may sign'),
    RULE.replace('signs','will soon sign'), RULE.replace('law','draft law'),
    RULE.replace('digital asset markets','parking fees'), RULE+' last year',
    HIT.replace('bank','cafe'), HIT.replace('Canadian','Fictional'),
    HIT.replace('Cedar Trust','Unnamed'), HIT.replace('hit','possibly hit'),
    HIT.replace("Trust'",'Trust”'), HIT.replace('hit','not hit'),
    HIT+' in a training exercise', HIT+' yesterday', 'Unconfirmed: '+HIT,
])
def test_unsupported(title):
    assert not context_evidence(item('x',title,CREDIT).sample)


@pytest.mark.parametrize('title',[HIT,RULE])
def test_substance_drift_and_budget(title):
    for r in [item('a',title, CREDIT, 'Correction: the initial report was inaccurate.'),
              item('a',title, 'Additional figures were announced.', CREDIT),
              item('a',title, CREDIT, observed_reason='different_decision'),
              item('a',title, CREDIT, provider='other'),
              item('a',title, CREDIT, published='2026-08-01T13:10:00Z')]:
        assert not run(r)[0]
    assert not run(item('a',title,CREDIT),budget=0)[0]


@pytest.mark.parametrize('title,alias,other', [
    (RULE, RULE.replace('signs a','officially signs'), RULE.replace('regulating','banning')),
    (HIT,HIT.replace('Leading','Major').replace('hit by a','is hit by'),HIT.replace('Cedar','Redwood')),
])
def test_equivalent_relays_and_distinct_actions(title,alias,other):
    rows = [item('a', title,CREDIT), item('b','BREAKING: '+alias+'.','https://example.test/second')]
    assert len(run(*rows)[0]) == 1
    assert len(run(*rows,item('c',other,CREDIT))[0]) == 2
    assert len(run(*rows,item('c',title,CREDIT,release='distinct-release'))[0]) == 2


def test_no_jurisdiction_catalog(monkeypatch):
    monkeypatch.setattr('shadow_context._jurisdictions',lambda:frozenset())
    assert not context_evidence(item('a',RULE,CREDIT).sample)


@pytest.mark.parametrize('title', [
    'President Silva signs a law regulating parking fees in Canada',
    'President Unnamed signs a law regulating banking services in Canada',
])
def test_no_fallthrough_for_known_jurisdictions(title):
    r = item('a', title, CREDIT)
    assert not context_evidence(r.sample)
    assert not run(r)[0]


def test_prior_domestic_financial_action_retained():
    r = item('a', 'Governor Silva signs a law regulating banking services in Canada', CREDIT)
    assert len(run(r)[0]) == 1
