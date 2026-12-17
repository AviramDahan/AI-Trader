"""Join only the three standalone Eurozone FINAL CPI prints from one relay burst."""
import re

FAMILY = 'eurozone_cpi'
_METRICS = {'CPI YOY': 'ez_yoy', 'CPI MOM': 'ez_mom', 'CORE CPI YOY': 'ez_core_yoy'}
_RATE = r'[+−-]?[0-9]{1,2}(?:\.[0-9]{1,4})?%'
_WIRE = re.compile(
    rf'(?:❗ *)?Eurozone ({"|".join(_METRICS)}) FINAL ACTUAL ({_RATE}) '
    rf'\(FORECAST ({_RATE}), PREVIOUS ({_RATE})\) \$MACRO(?:\|FJ)?', re.I | re.ASCII)


def _match(title):
    return _WIRE.fullmatch(' '.join(title.replace('\ufe0f', '').split()))


def signed_identity(title):
    # Legacy normalization strips punctuation, including the minus in a
    # sign-only correction. The canonical key drops the relay suffix first.
    return re.sub(r'[−-](?=[0-9])', 'minus ', title) if _match(title) else title


def parse(title, excerpt):
    match = _match(title)
    if not match or len(excerpt) >= 2000 or ' '.join(excerpt.replace('\ufe0f', '').split()) != title:
        return None  # No inference about dated recaps, extra baskets or revisions.
    from news_macro_release_groups import Bulletin

    # Neither the reference month nor the basis of PREVIOUS is stated.
    fields = tuple(value.replace('−', '-') for value in match.groups()[1:]) + ('',)
    return Bulletin(FAMILY, '', {_METRICS[match[1].upper()]: fields}, edition='סופי')


def coalesce(cur, row, key, now):
    """Both enqueues passed admission. Fold a distinct series into an untouched pending post."""
    from news_macro_release_groups import COLLECT_FOR, LABELS, public_release, render
    from news_pipeline import _published_time, _z
    from news_quality import source_facts

    if not (published := _published_time(row['published_at'])):
        return True
    # Include covered rows to reconstruct every displayed number from its
    # version-bound source. A fourth print or a repeated series is ambiguous.
    group = cur.execute("""
        SELECT n.title,n.source_facts_json,n.scope,n.provider,n.source_kind,n.publisher,
               n.published_at,n.content_hash,a.event_version,o.id AS outbox_id,o.dedupe_key,
               o.message,o.status,o.attempts,o.next_attempt_at,o.last_error
        FROM scanner_news_broadcast_alerts a
        JOIN scanner_news n ON n.id=a.news_id
        JOIN scanner_telegram_outbox o
          ON o.dedupe_key='market-news:' || CAST(n.id AS TEXT) || ':' || a.event_version
        WHERE a.channel='market' AND o.event_type='market_news' AND n.publisher=?
          AND n.published_at BETWEEN ? AND ? AND o.message LIKE ?
        ORDER BY o.id LIMIT 4""", (row['publisher'], _z(published - COLLECT_FOR),
                                   _z(published + COLLECT_FOR), '📰 ' + LABELS[FAMILY] + '%')).fetchall()
    if not 2 <= len(group) <= 3 or group[-1]['dedupe_key'] != key:
        return True
    anchor = group[0]
    deadline = _published_time(anchor['next_attempt_at'])
    if not deadline or now >= deadline or anchor['status'] != 'pending' or group[-1]['status'] != 'pending':
        return True
    covered = 'covered_by_eurozone_cpi:' + str(anchor['outbox_id'])
    if len(group) == 3 and (group[1]['status'] != 'cancelled' or group[1]['last_error'] != covered):
        return True

    def display(figures):
        return render(FAMILY, '', figures, edition='סופי')

    prior = {}
    for item in group:
        stamp = _published_time(item['published_at'])
        if (not stamp or stamp.date() != published.date() or not now - COLLECT_FOR <= stamp <= now
                or item['attempts'] or item['content_hash'] != item['event_version']):
            return True
        source = dict(item)
        release = public_release(source, source_facts(source))
        if not release or release.family != FAMILY or prior.keys() & release.figures.keys():
            return True
        if item['outbox_id'] != anchor['outbox_id'] and item['message'] != display(release.figures):
            return True
        if item['dedupe_key'] == key and anchor['message'] != display(prior):
            return True
        prior.update(release.figures)

    # Do not reset the deadline or overwrite a concurrent claim. The new
    # row was inserted in this same transaction and is not yet visible to senders.
    cur.execute("""UPDATE scanner_telegram_outbox SET message=?
        WHERE id=? AND message=? AND status='pending' AND attempts=0 AND next_attempt_at=?""",
        (display(prior), anchor['outbox_id'], anchor['message'], anchor['next_attempt_at']))
    if not cur.rowcount:
        return True
    cur.execute("""UPDATE scanner_telegram_outbox SET status='cancelled',last_error=?
        WHERE dedupe_key=? AND status='pending' AND attempts=0""", (covered, key))
    if cur.rowcount != 1:
        raise RuntimeError('eurozone_cpi_enqueue_changed')
    return False
