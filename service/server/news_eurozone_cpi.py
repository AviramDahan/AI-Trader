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


def _nearby(cur, row, published):
    from news_macro_release_groups import COLLECT_FOR, LABELS
    from news_pipeline import _z

    # Include covered rows to reconstruct every displayed number from its
    # version-bound source. A fourth print or a repeated series is ambiguous.
    return cur.execute("""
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


def _display(figures):
    from news_macro_release_groups import render

    return render(FAMILY, '', figures, edition='סופי')


def _covered(anchor):
    return 'covered_by_eurozone_cpi:' + str(anchor['outbox_id'])


def _figures(item):
    from news_macro_release_groups import public_release
    from news_quality import source_facts

    if item['attempts'] or item['content_hash'] != item['event_version']:
        return None
    source = dict(item)
    release = public_release(source, source_facts(source))
    if release and release.family == FAMILY:
        return release.figures
    return None


def _pending(group):
    """Verify the visible aggregate and its untouched individual source rows."""
    anchor = group[0]
    if anchor['status'] != 'pending' or not (original := _figures(anchor)):
        return None
    previous = original.copy()
    for item in group[1:]:
        fields = _figures(item)
        if (item['status'] != 'cancelled' or item['last_error'] != _covered(anchor)
                or not fields or item['message'] != _display(fields) or previous.keys() & fields.keys()):
            return None
        previous.update(fields)
    return previous if anchor['message'] == _display(previous) else None


def coalesce(cur, row, key, now):
    """Both enqueues passed admission. Fold a distinct series into an untouched pending post."""
    from news_macro_release_groups import COLLECT_FOR
    from news_pipeline import _published_time

    if not (published := _published_time(row['published_at'])):
        return True
    group = _nearby(cur, row, published)
    if not 2 <= len(group) <= 3 or group[-1]['dedupe_key'] != key:
        return True
    anchor, latest = group[0], group[-1]
    deadline = _published_time(anchor['next_attempt_at'])
    if not deadline or now >= deadline or latest['status'] != 'pending':
        return True
    for item in group:
        stamp = _published_time(item['published_at'])
        if not stamp or stamp.date() != published.date() or not now - COLLECT_FOR <= stamp <= now:
            return True
    previous, current = _pending(group[:-1]), _figures(latest)
    if (not previous or not current or previous.keys() & current.keys()
            or latest['message'] != _display(current)):
        return True

    # Do not reset the deadline or overwrite a concurrent claim. The new
    # row was inserted in this same transaction and is not yet visible to senders.
    cur.execute("""UPDATE scanner_telegram_outbox SET message=?
        WHERE id=? AND message=? AND status='pending' AND attempts=0 AND next_attempt_at=?""",
        (_display(previous | current), anchor['outbox_id'], anchor['message'], anchor['next_attempt_at']))
    if not cur.rowcount:
        return True
    cur.execute("""UPDATE scanner_telegram_outbox SET status='cancelled',last_error=?
        WHERE dedupe_key=? AND status='pending' AND attempts=0""", (_covered(anchor), key))
    if cur.rowcount != 1:
        raise RuntimeError('eurozone_cpi_enqueue_changed')
    return False


def split_before_edit(cur, row):
    """An edited source invalidates only its own figure, not the rest of a pending batch."""
    from news_pipeline import _published_time

    if not _match(row['title']) or not (published := _published_time(row['published_at'])):
        return
    group = _nearby(cur, row, published)
    if len(group) < 2:
        return
    anchor = group[0]
    members = [item for item in group[1:] if item['last_error'] == _covered(anchor)]
    key = f"market-news:{row['id']}:{row['content_hash']}"
    if (not members or not any(item['dedupe_key'] == key for item in [anchor, *members])
            or not _pending([anchor, *members])):
        return

    # Revert the first post only if nobody has claimed it. Release its intact
    # companions with their original deadlines. The edit gets ordinary reanalysis.
    obsolete = anchor['dedupe_key'] == key
    cur.execute("""UPDATE scanner_telegram_outbox SET message=?,status=?,last_error=?
        WHERE id=? AND message=? AND status='pending' AND attempts=0 AND next_attempt_at=?""",
        (_display(_figures(anchor)), 'cancelled' if obsolete else 'pending',
         'superseded_eurozone_cpi' if obsolete else None,
         anchor['outbox_id'], anchor['message'], anchor['next_attempt_at']))
    if not cur.rowcount:
        return
    for item in members:
        obsolete = item['dedupe_key'] == key
        cur.execute("""UPDATE scanner_telegram_outbox SET status=?,last_error=?
            WHERE id=? AND message=? AND status='cancelled' AND attempts=0 AND last_error=?""",
            ('cancelled' if obsolete else 'pending', 'superseded_eurozone_cpi' if obsolete else None,
             item['outbox_id'], item['message'], _covered(anchor)))
        if cur.rowcount != 1:
            raise RuntimeError('eurozone_cpi_member_changed')
