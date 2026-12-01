"""Revalidate personal-news subscriptions immediately before Telegram delivery.

No ticker-specific code, AI calls, message-text parsing or trading writes.
Uses persisted news references in application-generated outbox dedupe keys.
"""
from database import get_db_connection


def personal_delivery_message(event):
    """Return a message for the still-relevant original recipients, or cancel.

    A closed position can remain relevant via an enabled watchlist (and vice
    versa). A pending notice is never promoted to the broad-news tier here:
    that tier has its own stricter filters. Sent messages/history are untouched.
    """
    from news_pipeline import _news_alert_message, _notification_subject, _watchlist_alert_message
    from news_public_importance import enabled as strict_news_quality
    from news_watchlist_editorial import (already_covered, decision,
        enabled as watchlist_editorial_enabled, public_watchlist_subject)
    parts = event['dedupe_key'].split(':')
    conn = get_db_connection()
    try:
        if parts[0] in {'news', 'watchlist-news'} and len(parts) >= 4 and parts[1].isdigit():
            news = conn.execute('SELECT * FROM scanner_news WHERE id=?', (int(parts[1]),)).fetchone()
            original = set(parts[-1].split(','))
        elif parts[0] == 'position-news' and len(parts) == 2:
            news = conn.execute('SELECT * FROM scanner_news WHERE fingerprint=?', (parts[1],)).fetchone()
            original = {news['ticker']} if news else set()
        else:
            return None
        if not news or not original:
            return None
        from news_quality import PUBLIC_EDITORIAL_VERSION, public_headline_complete, unvetoed_public_flow

        ungated = unvetoed_public_flow()
        if ungated:
            from news_public_noise import public_noise_reason

            if public_noise_reason(dict(news)):
                return None
            if (news['quality_version'] == PUBLIC_EDITORIAL_VERSION
                    and not public_headline_complete(news['title'], news['title_he'])):
                return None
        if parts[0] in {'news', 'watchlist-news'} and len(parts) >= 4:
            review = conn.execute('SELECT content_version FROM news_publication_audit WHERE news_id=?', (news['id'],)).fetchone()
            if review and review['content_version'] != parts[2]:
                # A pending old event must not be rebuilt from a newer draft:
                # that would send the same new version twice under two keys.
                return None
        placeholders = ','.join('?' for _ in original)
        params = tuple(sorted(original))
        held = {r['ticker']: r['company'] for r in conn.execute(f"""
            SELECT ticker,company FROM scanner_trades WHERE status='open'
            AND remaining_quantity>0 AND is_shadow=0 AND ticker IN ({placeholders})""", params)}
        watched = {r['ticker']: r['company'] for r in conn.execute(f"""
            SELECT ticker,company FROM scanner_news_watchlist
            WHERE enabled=1 AND ticker IN ({placeholders})""", params)}
        if ungated:
            source = dict(news)
            watched = {ticker: company for ticker, company in watched.items()
                       if public_watchlist_subject(source, ticker, company)[0]}
        elif strict_news_quality():
            watched = {ticker: company for ticker, company in watched.items()
                       if _notification_subject(dict(news), ticker, company or "", watchlist=parts[0]=='watchlist-news')}
        if parts[0] == 'watchlist-news' and watchlist_editorial_enabled():
            from datetime import datetime, timezone
            from news_pipeline import watchlist_issuer_tickers

            row = dict(news)
            now = datetime.now(timezone.utc)
            for ticker, company in list(watched.items()):
                reason, fact = decision(row, ticker, company)
                if reason or (fact and event.get('id') and already_covered(
                        conn, watchlist_issuer_tickers(ticker), fact, row, now, company=company, delivery_id=event['id'])):
                    del watched[ticker]
        active = {**watched, **held}
        if not active:
            return None
        row = dict(news)
        from news_evidence import decorate
        decorate(conn.cursor(), row)
        row.update(ticker=', '.join(sorted(active)),
                   company=', '.join(sorted({c for c in active.values() if c})),
                   impact=row.get('impact') or row.get('sentiment') or 'unclear',
                   materiality=row.get('materiality') or 'low')
        if not held:
            return _watchlist_alert_message(row)
        message = _news_alert_message(row)
        if set(watched) - set(held):
            message = message.replace('חדשות לפוזיציה פתוחה', 'חדשות לתיק ולמעקב', 1)
        return message
    finally:
        conn.close()
