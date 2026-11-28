"""Bounded intake-only evaluation for approved public Telegram channels."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
import re

from operation_mode import news_only


CHANNELS = {'nikkeiasia': 1757265907, 'techcrunchcom': 1375161109}
KEY_PREFIX = 'telegram_editorial_trial:'
DURATION = timedelta(days=7)
MAX_PAGE = 25
MAX_RETAINED = 60
_CHIP_SHIPMENT_PAUSE = re.compile(
    r'\b(?:halts?|suspends?|pauses?|hits? (?:the )?pause on)\b.{0,35}\bchips? shipments?\b', re.I)
_ENERGY_REQUIREMENT = re.compile(
    r'\b(?:LNG|oil|gas) exporters?\b.{0,25}\bmust (?:reserve|redirect|set aside)\b', re.I)
_ENACTED = re.compile(r'\b(?:law passed|passed by parliament|law enacted|legislation.{0,30}approved)\b', re.I)


def _read_state(channel):
    from database import get_db_connection
    with get_db_connection() as conn:
        stored = conn.execute('SELECT value_json FROM scanner_settings WHERE key=?',
                              (KEY_PREFIX + channel,)).fetchone()
        return json.loads(stored['value_json']) if stored else {}


def _classify(channel, title, excerpt, watchlist):
    from news_pipeline import _notification_subject
    from news_topic_materiality import market_has_material_fact
    from news_watchlist_editorial import decision

    row = {'title': title, 'source_facts_json': json.dumps({'source_excerpt': excerpt})}
    tickers = []
    for entry in watchlist:
        ticker, company = entry['ticker'], entry['company'] or ''
        if not _notification_subject(row, ticker, company, watchlist=True):
            continue
        reason, _ = decision(row, ticker, company)
        if not reason or (
                reason == 'watchlist_material_fact_missing' and _CHIP_SHIPMENT_PAUSE.search(title)):
            tickers.append(ticker)
    if tickers:
        return 'watchlist', tickers
    if channel == 'nikkeiasia' and (market_has_material_fact(title, excerpt)
                                  or (_ENERGY_REQUIREMENT.search(title) and _ENACTED.search(excerpt))):
        return 'market', []
    return None, []


def _save_observation(channel, state, posts, current):
    from database import get_db_connection
    with get_db_connection() as conn:
        if posts:
            watchlist = [dict(row) for row in conn.execute("""SELECT ticker,company FROM scanner_news_watchlist
                WHERE enabled=1 ORDER BY ticker LIMIT 200""")]
            retained = list(state.get('candidates', []))
            cutoff = (current - timedelta(hours=24)).isoformat()[:19]
            for published, title, public_excerpt in posts:
                state['observed'] += 1
                lane, tickers = _classify(channel, title, public_excerpt, watchlist)
                if not lane:
                    continue
                state['qualified'] += 1
                overlap = bool(conn.execute("""SELECT 1 FROM scanner_news
                    WHERE provider='telegram_channels' AND published_at>=? AND lower(title)=lower(?) LIMIT 1""",
                    (cutoff, title)).fetchone())
                state['exact_overlap'] += int(overlap)
                retained.append({'published_at': published, 'title': title, 'lane': lane,
                                 'tickers': tickers, 'exact_overlap': overlap})
            state['candidates'] = retained[-MAX_RETAINED:]
        conn.execute("""INSERT INTO scanner_settings(key,value_json,updated_at) VALUES(?,?,?)
            ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at""",
            (KEY_PREFIX + channel, json.dumps(state), current.isoformat()))
        conn.commit()


async def _read_channel(client, channel, state, current):
    entity = await client.get_entity(channel)
    if (getattr(entity, 'id', None) != CHANNELS[channel] or not getattr(entity, 'broadcast', False)
            or getattr(entity, 'megagroup', False) or (getattr(entity, 'username', '') or '').lower() != channel):
        raise ValueError('trial_source_identity_mismatch')
    if 'started_at' not in state:
        latest = await client.get_messages(entity, limit=1)
        return dict(started_at=current.isoformat(), last_id=max((int(m.id) for m in latest), default=0),
                    observed=0, qualified=0, exact_overlap=0, candidates=[]), []
    cursor = state['last_id']
    messages = await client.get_messages(entity, limit=MAX_PAGE, min_id=cursor, reverse=True)
    posts = []
    for msg in messages:
        published = getattr(msg, 'date', None)
        content = (getattr(msg, 'message', '') or '').strip()
        if (msg.id <= cursor or not content or not published or getattr(msg, 'action', None)
                or not current - timedelta(hours=6) <= published <= current):
            continue
        # Store public headlines only, without embedded URLs or copied bodies.
        title = ' '.join(re.sub(r'https?://\S+', '', content.splitlines()[0]).split())[:450]
        if title:
            posts.append((published.isoformat(), title, content[:1500]))
    return {**state, 'last_id': max(cursor, max((int(m.id) for m in messages), default=cursor))}, posts


async def collect_trial_sources(client, current=None):
    if not news_only():
        return
    current = current or datetime.now(timezone.utc)
    for channel in CHANNELS:
        try:
            state = await asyncio.to_thread(_read_state, channel)
            started = state.get('started_at')
            if started and current >= datetime.fromisoformat(started) + DURATION:
                if state.get('status') != 'complete':
                    await asyncio.to_thread(_save_observation, channel, {**state, 'status': 'complete'}, [], current)
                continue
            retry_at = state.get('retry_at')
            if retry_at and current < datetime.fromisoformat(retry_at):
                continue
            try:
                state, posts = await asyncio.wait_for(_read_channel(client, channel, state, current), timeout=7)
            except Exception as exc:
                wait = max(300, int(getattr(exc, 'seconds', 0) or 0))
                state['retry_at'] = (current + timedelta(seconds=wait)).isoformat()
                await asyncio.to_thread(_save_observation, channel, {**state, 'status': 'unavailable',
                                        'error': type(exc).__name__}, [], current)
                continue
            state.pop('retry_at', None)
            state.pop('error', None)
            await asyncio.to_thread(_save_observation, channel, {**state, 'status': 'collecting',
                                    'last_success_at': current.isoformat()}, posts, current)
        except Exception:
            # A trial or stats write cannot restart or delay delivery from
            # ordinary sources beyond the bounded trial read.
            continue
