"""Focused controls for report completeness and source identity."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from news_public_facts import (
    MISSING, OMITTED, UNGROUNDED, exact_document_excerpt, message_reason, source_reason,
)


def candidate(title, excerpt='', provider='telegram_channels'):
    return {'title': title, 'provider': provider,
            'source_facts_json': json.dumps({'source_excerpt': excerpt})}


def test_known_release_needs_a_finding_and_short_action_headlines_still_work():
    good = (
        'Microsoft appoints new chief executive',
        'Fed keeps key interest rate unchanged',
        'Synthetic reports Q3 results as revenue rises to $5 billion',
        'Argo launches its satellite weather app',
        'Regulator approves drug following Phase 3 trial results',
    )
    assert all(source_reason(candidate(title)) is None for title in good)
    assert source_reason(candidate('Synthetic releases third quarter results', provider='yahoo_priority')) == MISSING
    assert source_reason(candidate('Agency publishes a new annual report on bank risks')) == MISSING
    assert source_reason(candidate('הרשות מפרסמת דוח שנתי')) == MISSING
    assert source_reason(candidate('Consumer Price Index: October 2026', provider='bls')) == MISSING
    assert source_reason(candidate('Synthetic issues a cybersecurity progress report',
                                   'Synthetic has released an updated report.')) == MISSING


def test_numbers_units_period_and_commentary_boundary():
    row = candidate('Euro area bank interest rate statistics: October 2026',
                    'Mortgage interest increased by 9 basis points to 3.71 percent.')
    title = 'ריבית על הלוואות חדשות · אוקטובר 2026'
    assert message_reason(row, f'{title}\nריבית המשכנתאות עלתה ל־3.71% ב־9 נקודות בסיס') is None
    assert message_reason(row, f'{title}\nריבית המשכנתאות עלתה ב־9 נקודות בסיס') == OMITTED
    assert message_reason(row, f'{title}\nריבית המשכנתאות עלתה ל־3.72%') == UNGROUNDED
    assert message_reason(row, f'{title}\nריבית המשכנתאות עלתה ל־3.71 נ״ב') == UNGROUNDED
    assert message_reason(row, f'{title}\nריבית המשכנתאות ירדה ב־9 נקודות בסיס ל־3.71%') == UNGROUNDED
    assert message_reason(row, 'ריבית המשכנתאות עלתה ל־3.71% בנובמבר 2026') == OMITTED
    assert message_reason(row, f'{title}\n\nמשמעות אפשרית (AI): הריבית עלתה ל־3.71%') == OMITTED


def test_results_and_nonnumeric_milestone_are_checked():
    results = candidate('Synthetic reports Q3 financial results',
                        'Revenue reached 5.20 billion and earnings rose 10 percent.', 'yahoo_priority')
    assert message_reason(results, 'תוצאות הרבעון Q3\nההכנסות הסתכמו ב־5.2 מיליארד דולר') is None
    assert message_reason(results, 'תוצאות רבעון שלישי\nההכנסות הסתכמו ב־5.2 מיליארד דולר') is None
    assert message_reason(results, 'תוצאות Q2\nההכנסות הסתכמו ב־5.2 מיליארד דולר') == OMITTED
    digital = candidate('ECB publishes new digital euro progress report',
                        'The pilot is due to start during the second half of 2027.', 'ecb')
    assert message_reason(digital, 'ה־ECB פרסם דוח על האירו הדיגיטלי') == OMITTED
    assert message_reason(digital, 'הפיילוט מתוכנן להתחיל במחצית השנייה של 2027') is None
    assert message_reason(digital, 'הפיילוט מתוכנן להתחיל במחצית השנייה של 2028') == OMITTED


def test_an_explicit_report_conclusion_keeps_its_uncertainty():
    row = candidate('Agency releases annual report on fuel markets',
                    'The agency released its annual review. The report concludes that, '
                    '“coordination among suppliers in the U.S. fuel market is unlikely.”', 'ftc')
    title = 'הרשות פרסמה דוח שנתי על שוק הדלק'
    assert source_reason(row) is None
    assert message_reason(row, title + '\nלפי הדוח, תיאום מחירים בין הספקים אינו סביר.') is None
    assert message_reason(row, title + '\nסבירות נמוכה לתיאום מחירים בין הספקים לפי הדוח.') is None
    assert message_reason(row, title + '\nלפי הדוח, תיאום מחירים בין הספקים סביר.') == UNGROUNDED
    assert message_reason(row, title + '\nהדוח אושר לפרסום היום.') == OMITTED
    assert message_reason(row, title + '\nלפי הדוח: לא סביר.') == OMITTED
    assert message_reason(row, title + '\nמשמעות אפשרית (AI): תיאום מחירים אינו סביר.') == OMITTED


def test_a_report_announcement_or_out_of_context_assessment_is_still_incomplete():
    title = 'Agency releases annual report on fuel markets'
    assert source_reason(candidate(title, 'The report concludes today. New legislation is unlikely.')) == MISSING
    assert source_reason(candidate(title, 'The report concludes that the subject was discussed.')) == MISSING
    assert source_reason(candidate(title, 'The agency named its new assessment report.')) == MISSING


def test_report_can_state_absence_of_evidence_without_a_number():
    row = candidate('Agency publishes a cybersecurity report',
                    'The study determines that there is no evidence of coordinated access to the systems.')
    assert source_reason(row) is None
    assert message_reason(row, 'על פי הדוח, אין ראיות לגישה מתואמת למערכות.') is None
    assert message_reason(row, 'על פי הדוח, נמצאו ראיות לגישה מתואמת למערכות.') == UNGROUNDED
    insufficient = candidate('Agency publishes a cybersecurity report',
                             'The study determines that there is insufficient evidence of coordinated access to the systems.')
    assert message_reason(insufficient, 'על פי הדוח, אין די ראיות לגישה מתואמת למערכות.') is None
    assert message_reason(insufficient, 'על פי הדוח, אין ראיות לגישה מתואמת למערכות.') == UNGROUNDED


def test_retained_excerpt_cannot_cross_document_time_or_conflicting_versions():
    row = {**candidate('Agency publishes a progress report'), 'url': 'https://example.test/report',
           'published_at': '2026-12-02T09:00:00Z'}
    excerpt = 'The agency completed the inspection of the western bridge last Wednesday.'
    peer = dict(url=row['url'], published_at=row['published_at'], provider='another_provider',
                raw_metadata_json=json.dumps({'title': row['title'], 'source_excerpt': excerpt}))
    assert exact_document_excerpt(row, [peer]) == excerpt
    assert not exact_document_excerpt(row, [{**peer, 'url': 'https://example.test/different'}])
    assert not exact_document_excerpt(row, [{**peer, 'published_at': '2026-12-01T09:00:00Z'}])
    assert not exact_document_excerpt(row, [peer, {**peer, 'raw_metadata_json': json.dumps({
        'title': row['title'], 'source_excerpt': 'The agency opened a second site.'})}])


def test_retained_findings_bind_original_spans_to_numbers_period_and_uncertainty():
    from news_public_facts import finding_evidence

    title = 'Euro area bank interest rate statistics: October 2026'
    original = 'In the U.S. the sample differed. Household interest rates increased by 7 basis points to 3.45%.'
    assert finding_evidence(title, original) == [{
        'excerpt': 'Household interest rates increased by 7 basis points to 3.45%.',
        'periods': ['October 2026'],
        'values': [['3.45', 'percent'], ['7', 'bps']],
        'assessment': None,
    }]
    title = 'Agency releases annual report on fuel markets'
    phrase = 'The report finds that there is insufficient evidence of coordinated pricing in the U.S. ethanol market.'
    assert finding_evidence(title, phrase)[0] == {
        'excerpt': phrase, 'periods': [], 'values': [], 'assessment': 'insufficient_evidence',
    }
    assert not finding_evidence(title, title)
