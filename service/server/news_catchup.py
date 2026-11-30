"""Operator-only, same-day recovery for eligible public news that was never queued."""
import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


CATCHUP_VERSION = -3
LOCAL_ZONE = ZoneInfo('Asia/Jerusalem')


def day_start(current):
    return current.astimezone(LOCAL_ZONE).replace(hour=0, minute=0, second=0, microsecond=0)


def active_catchup(row, current):
    if row.get('quality_version') != CATCHUP_VERSION:
        return False
    published = datetime.fromisoformat(row['published_at'].replace('Z', '+00:00'))
    return day_start(current) <= published <= current


def recover(conn, current, limit, *, apply):
    from news_pipeline import _begin_news_ingestion, _company_for_ticker, _notification_subject, _z, watchlist_issuer_tickers
    from news_public_importance import enabled, row_publication_check
    from news_quality import PUBLIC_EDITORIAL_VERSION
    from news_watchlist_editorial import decision
    from operation_mode import news_only
    from news_events.control import state

    if not news_only() or not enabled() or state(conn.cursor())['mode'] == 'canonical':
        raise RuntimeError('legacy public news-only mode required')
    cur = conn.cursor()
    if apply:
        _begin_news_ingestion(cur)
    stamp = _z(current)
    watch = {r['ticker']: r['company'] for r in cur.execute(
        'SELECT ticker,company FROM scanner_news_watchlist WHERE enabled=1')}
    companies = dict(watch)
    rows = cur.execute("""SELECT n.*,j.id AS job_id FROM scanner_news n
        JOIN scanner_news_jobs j ON j.news_id=n.id
        WHERE n.published_at BETWEEN ? AND ?
          AND n.scope IN ('market','watchlist','universe')
          AND n.signal_id IS NULL AND n.duplicate_of IS NULL
          AND COALESCE(n.quality_version,0) NOT IN (?,-2,?)
          AND j.status IN ('done','stale_skipped')
          AND NOT EXISTS(SELECT 1 FROM scanner_news_watchlist_alerts a WHERE a.news_id=n.id)
          AND NOT EXISTS(SELECT 1 FROM scanner_news_broadcast_alerts a WHERE a.news_id=n.id)
        ORDER BY CASE n.scope WHEN 'watchlist' THEN 0 WHEN 'market' THEN 1 ELSE 2 END,
                 n.published_at DESC, n.id DESC LIMIT 4000""",
        (_z(day_start(current)), stamp, CATCHUP_VERSION, PUBLIC_EDITORIAL_VERSION)).fetchall()
    totals, selected = Counter(), []
    for item in rows:
        row = dict(item)
        scope = row['scope']
        tickers = json.loads(row['verified_tickers_json'] or '[]')
        if scope == 'market':
            allowed = not tickers and row_publication_check(row, event_type='market_news')[0]
        else:
            symbols = set(tickers)
            if scope == 'watchlist':
                symbols = {t for s in symbols for t in watchlist_issuer_tickers(s, title=row['title'])} & watch.keys()
            elif row.get('materiality') not in {'medium', 'high'} or not row_publication_check(row)[0]:
                continue
            allowed = False
            for ticker in sorted(symbols):
                if ticker not in companies:
                    companies[ticker] = _company_for_ticker(cur, ticker)
                if (_notification_subject(row, ticker, companies[ticker], watchlist=True)
                        and not decision(row, ticker, companies[ticker], allow_wire_integration=scope=='watchlist')[0]):
                    allowed = True
                    break
        if not allowed:
            continue
        # Existing alert/version and URL receipts remain authoritative even if
        # the canonical row changed. Semantic checks run in the normal worker.
        delivery = cur.execute("""SELECT 1 FROM scanner_news seen
            WHERE (seen.id=? OR seen.url=? OR seen.canonical_key=? OR seen.content_hash=?)
              AND (EXISTS(SELECT 1 FROM scanner_news_watchlist_alerts a WHERE a.news_id=seen.id)
                OR EXISTS(SELECT 1 FROM scanner_news_broadcast_alerts a WHERE a.news_id=seen.id)
                OR EXISTS(SELECT 1 FROM scanner_telegram_outbox o
                  WHERE o.dedupe_key LIKE ('market-news:' || CAST(seen.id AS TEXT) || ':%')
                    OR o.dedupe_key LIKE ('watchlist-news:' || CAST(seen.id AS TEXT) || ':%')
                    OR o.dedupe_key LIKE ('stock-news:' || CAST(seen.id AS TEXT) || ':%')))
            LIMIT 1""", (row['id'], row['url'], row['canonical_key'], row['content_hash'])).fetchone()
        if delivery:
            continue
        totals[scope] += 1
        if len(selected) < limit:
            selected.append(row)
    if apply:
        for row in selected:
            cur.execute("""UPDATE scanner_news SET analysis_status='pending_analysis',
                quality_version=?, analysis_error=NULL, updated_at=? WHERE id=?""",
                        (CATCHUP_VERSION, stamp, row['id']))
            cur.execute("""UPDATE scanner_news_jobs SET status='pending',attempts=0,
                next_attempt_at=?,last_error=NULL,updated_at=? WHERE id=?""", (stamp, stamp, row['job_id']))
    return {'eligible': dict(totals), 'selected': dict(Counter(row['scope'] for row in selected)),
            'queued': len(selected) if apply else 0, 'scanned': len(rows)}


def main():
    from database import get_db_connection, using_postgres

    parser = argparse.ArgumentParser()
    parser.add_argument('--day', required=True)
    parser.add_argument('--limit', type=int, default=25, choices=range(1, 51), metavar='1..50')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    current = datetime.now(timezone.utc)
    if args.day != current.astimezone(LOCAL_ZONE).date().isoformat():
        parser.error('the requested Israel calendar day must still be current')
    with get_db_connection() as conn:
        if using_postgres():
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'
                         if not args.apply else 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            conn.execute("SET LOCAL statement_timeout='5s'")
            conn.execute("SET LOCAL lock_timeout='2s'")
        print(json.dumps(recover(conn, current, args.limit, apply=args.apply)))


if __name__ == '__main__':
    main()
