import { opsTime, type NewsObservation } from './adminSystemModel'

const labels: Record<string, string> = {
  pending: 'בהמתנה לעיבוד', analyzed: 'נותחו', translated: 'תורגמו', duplicate: 'כפילות',
  error: 'כשל עיבוד', stale: 'התיישנו', filtered: 'סוננו', disabled: 'כבוי', other: 'אחר',
  queued_in_window: 'נכנסו לתור', acknowledged: 'שליחה אושרה', awaiting_ack: 'ממתינות לאישור',
  failed: 'נכשלו', cancelled: 'בוטלו', discovered: 'נקלטו מ־SEC', processed: 'עובדו',
  delivery_stopped: 'השליחה נעצרה', processed_without_notice: 'עובדו בלי הודעה בתור',
  identity_unverified: 'זהות לא אומתה', insufficient_information: 'מידע חסר',
  quality_failed: 'לא עברו בקרת איכות', stale_content: 'תוכן התיישן',
  news_pipeline_fenced: 'מסלול פרסום חסום', company_report_requires_structured_filing: 'אין דוח מובנה',
  disabled_by_configuration: 'כבוי בהגדרות', missing_credentials: 'ללא הרשאות יעד',
  news_cutover_fence: 'מעבר בין מסלולים', canonical_safety_rollback: 'חזרה למסלול קודם',
  market_news: 'חדשות שוק', stock_news: 'חדשות מניות', watchlist_news: 'מניות במעקב',
  position_news: 'חדשות פוזיציות', watchlist_news_correction: 'תיקוני מעקב', correction: 'תיקונים',
  trump_truth_post: 'טראמפ', sec_intelligence: 'דיווחי SEC ותוצאות', ownership_activity: 'תנועות פנים',
  buyback_activity: 'רכישות עצמיות', analyst_update: 'עדכוני אנליסטים', company_report: 'דיווחי חברות',
  portfolio_watchlist: 'תיק ומעקב', important_stock_news: 'חדשות מניות חשובות',
  news_digest: 'סיכום חדשות', company: 'חברות', macro: 'מאקרו', industry: 'ענפים', world: 'עולם',
  report_source_empty: 'תוכן המקור חסר', report_finding_unrecognized: 'יש תוכן, לא זוהתה מסקנה',
  public_news_source_fact_missing: 'ממצא חסר במקור',
  public_news_fact_missing_from_message: 'ממצא חסר בתרגום', public_news_fact_not_grounded: 'תרגום אינו תואם למקור',
  public_news_exact_sent_before_model: 'עותק שכבר נמסר, נחסך תרגום',
  publication_gate_already_sent: 'כבר נמסרה ידיעה על האירוע',
  retrying_translation: 'תרגום לא שלם',
  material_change_not_established: 'המקור לא מבהיר מה השתנה',
  catalyst_not_established: 'לא זוהתה סיבה לתנועת המחיר',
  watchlist_material_fact_missing: 'אין עובדה מהותית על החברה במעקב',
  watchlist_subject_not_verified: 'החברה במעקב אינה מזוהה כנושא',
  scheduled_results_without_actuals: 'צפי לפני הדוח',
  retrospective_without_current_result: 'סקירה של דוח קודם',
  unconfirmed_development: 'התפתחות ללא אישור',
  licensed_no_market_fact: 'אין עובדה רלוונטית לשוק במקור',
  received: 'התקבלו', ingested: 'נשמרו', rejected_assignment: 'שיוך לא אומת', rejected_date: 'תאריך נדחה',
}

function countsLine(counts: Record<string, number>, fields = Object.keys(counts)) {
  return fields.map(field => `${labels[field] ?? 'אחר'} ${counts[field] ?? 0}`).join(' · ')
}

export function AdminNewsCoverage({ data, retained }: { data?: NewsObservation; retained: boolean }) {
  if (!data || data.status !== 'observed') {
    return <section className="ops-infrastructure"><h2>חדשות וכיסוי דוחות</h2><p>המדידה אינה זמינה כרגע.</p></section>
  }
  const { sources, delivery, earnings, report_holds } = data
  const sourceYield = data.source_yield
  return <section className="ops-infrastructure" aria-label="חדשות וכיסוי דוחות">
    <h2>חדשות וכיסוי דוחות</h2>
    <p>{retained ? 'נתונים שמורים · ' : ''}תצפית מ־<bdi>{opsTime(data.observed_at)}</bdi> · שעון ישראל</p>
    <div className="ops-stage-cards">
      <details className="ops-card">
        <summary><h3>קליטה ועיבוד לפי מקור</h3><p>{data.news_hours} השעות האחרונות</p></summary>
        <div className="ops-evidence ops-providers">
          <p>ידיעה אחת יכולה להיקלט מכמה מקורות. אישורי השליחה נספרים רק כשנמצא קשר ישיר לרשומת הידיעה.</p>
          {sources.partial && <p>המדגם חלקי.</p>}
          {!sources.rows.length && <p>אין קליטות שמורות בחלון.</p>}
          {sources.rows.map(row => <div className="ops-provider" key={row.provider}>
            <strong><bdi>{row.provider}</bdi></strong>
            <p>{row.receipts} קליטות · {row.items} ידיעות · {row.linked_acknowledged} ידיעות עם אישור שליחה מקושר</p>
            {sourceYield && <small>פרסומים ששויכו לקליטה ראשונה: {sourceYield.rows.find(provider => provider.provider === row.provider)?.first_published
              ?? (sourceYield.partial ? 'טרם אומת במדגם' : 0)}</small>}
            <p>{countsLine(row.stages)}</p>
            {Object.keys(row.reasons).length > 0 && <p>{countsLine(row.reasons)}</p>}
            {row.latest_check && <small>מוני המקור בבדיקה האחרונה <bdi>{opsTime(row.latest_check.at)}</bdi><br />{countsLine(row.latest_check.counts)}</small>}
          </div>)}
        </div>
      </details>
      <details className="ops-card">
        <summary><h3>תרומה ייחודית לפי מקור</h3><p>{data.news_hours} השעות האחרונות</p></summary>
        <div className="ops-evidence ops-providers">
          {!sourceYield ? <p>שיוך למקור הראשון אינו זמין במסלול הזה.</p> : <>
            <p>כל ידיעה נספרת פעם אחת למקור הראשון שקלט אותה אצלנו, כאשר נקלטה וקיבלה אישור שליחה בחלון.</p>
            {sourceYield.partial && <p>המדגם חלקי. {sourceYield.unlinked_articles} ידיעות ו־{sourceYield.unlinked_digest_pages} סיכומים ללא שיוך ודאי.</p>}
            {!sourceYield.rows.length && <p>אין ידיעות עם שיוך ואישור שליחה שניתן לאמת בחלון.</p>}
            {sourceYield.rows.map(row => <div className="ops-provider" key={row.provider}>
              <strong><bdi>{row.provider}</bdi></strong>
              <p>{row.first_published} ידיעות ייחודיות · {row.watched_tickers} סימבולים פעילים שקיבלו עדכון בטופיק המעקב</p>
              <p>{countsLine(row.categories)}<br />{countsLine(row.topics)}</p>
            </div>)}
          </>}
        </div>
      </details>
      {report_holds && <details className="ops-card">
        <summary><h3>למה דוחות נעצרו</h3><p>{data.news_hours} השעות האחרונות</p></summary>
        <div className="ops-evidence ops-providers">
          <p>הסיבה האחרונה שנשמרה לכל דוח במדגם הקליטות.</p>
          {report_holds.partial && <p>המדגם חלקי.</p>}
          {!report_holds.rows.length && <p>אין במדגם דוחות עם סיבת עצירה מתועדת.</p>}
          {report_holds.rows.map(row => <div className="ops-provider" key={row.provider}>
            <strong><bdi>{row.provider}</bdi></strong>
            <p>{countsLine(row.reasons)}</p>
          </div>)}
        </div>
      </details>}
      <details className="ops-card">
        <summary><h3>תור ואישורי שליחה</h3><p>{data.news_hours} השעות האחרונות</p></summary>
        <div className="ops-evidence ops-providers">
          <p>החלוקה היא לפי מסלול או סוג הודעה שמור. אישור שליחה עשוי להתייחס להודעה שנכנסה לתור לפני החלון.</p>
          {delivery.partial && <p>המדגם חלקי.</p>}
          {!delivery.rows.length && <p>אין תנועות בתור בחלון.</p>}
          {delivery.rows.map(row => <div className="ops-provider" key={`${row.basis}:${row.route}`}>
            <strong>{labels[row.route]} · {row.basis === 'canonical_route' ? 'מסלול שמור' : 'סוג הודעה'}</strong>
            <p>{countsLine(row.counts, ['queued_in_window', 'acknowledged', 'awaiting_ack', 'failed', 'cancelled', 'disabled'])}</p>
            {Object.keys(row.reasons).length > 0 && <p>{countsLine(row.reasons)}</p>}
          </div>)}
        </div>
      </details>
      <details className="ops-card">
        <summary><h3>דוחות רשמיים לחברות במעקב</h3><p>{data.report_days} הימים האחרונים</p></summary>
        <div className="ops-evidence ops-providers">
          <p>ספירה לפי דוחות 10-Q ו־10-K ותיקוניהם שנקלטו אצלנו. מניות של אותה חברה עשויות להציג אותו דוח. אישור שליחה מקושר לפי מזהה הדוח.</p>
          {earnings.partial && <p>המדגם חלקי.</p>}
          {!earnings.rows.length && <p>אין חברות פעילות במעקב.</p>}
          {earnings.rows.map(row => <div className="ops-provider" key={row.ticker}>
            <strong><bdi>{row.ticker}</bdi></strong>
            <p>{row.counts === null ? 'מיפוי ל־SEC לא אומת' : !row.counts.discovered ? 'אין דוח שנקלט אצלנו בחלון' :
              countsLine(row.counts, ['discovered', 'processed', 'acknowledged', 'processed_without_notice', 'awaiting_ack', 'delivery_stopped'])}</p>
            {row.counts !== null && <small>{row.discovery_checked_at ? <>בדיקת SEC אחרונה <bdi>{opsTime(row.discovery_checked_at)}</bdi></> : 'אין בדיקת SEC מתועדת'}</small>}
          </div>)}
        </div>
      </details>
    </div>
  </section>
}
