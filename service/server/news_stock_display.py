"""Display-only direction for unscored public stock headlines."""
import re

_UNCERTAIN = re.compile(
    r"\?|\b(?:not|no|never|without|denies|denied|fails? to report|rumou?rs?|"
    r"possible|possibly|potential|could|would|should|may|might|if|expects?|"
    r"expected|hopes?|plans? to|reportedly|preview|unlikely|likely|whether|"
    r"despite|although|however|but|while|amid|rival|competitor|supplier|"
    r"partner|customer's|against|avoids?|reverses?)\b|n['’]t\b", re.I)
_OUTLOOK = (r"(?:its |our )?(?:(?:annual|quarterly|full[- ]year|fy\d{0,4}|q[1-4]|202\d) )?"
            r"(?:(?:earnings|eps|revenue|sales|profit|growth) )?(?:guidance|outlook|forecast)")
_TRIAL = r"(?:phase (?:[123]|i{1,3})[ab]? (?:clinical )?(?:trial |study )?|clinical trial )results"
_COURT = r"(?:(?:us|uk|eu|federal|supreme|high) )*(?:court challenge|appeal|lawsuit|patent case)"
_POSITIVE = re.compile(
    rf"\b(?:(?:reports?|announces?|reported|announced) positive {_TRIAL}|"
    rf"(?:raises?|raised|boosts?|boosted) {_OUTLOOK}|"
    rf"(?:wins?|won) (?:{_COURT}|(?:a |the )?(?:new |multi-year |supply |government |"
    r"\$[\d,.]+ (?:million |billion )?){0,4}contract)|"
    r"(?:receives?|gets?|wins?) fda approval|(?:meets?|met) (?:its |the )?primary endpoint|"
    r"(?:beats?|tops?) (?:earnings|profit|revenue|eps) (?:estimates|expectations))\b", re.I)
_NEGATIVE = re.compile(
    rf"\b(?:(?:reports?|announces?|reported|announced) negative {_TRIAL}|"
    rf"(?:cuts?|cut|lowers?|lowered|slashes?|withdraws?) {_OUTLOOK}|"
    rf"(?:loses?|lost) {_COURT}|(?:issues?|issued) (?:a )?profit warning|"
    r"(?:files?|filed) for (?:chapter 11|bankruptcy)|"
    r"(?:misses|missed|fails? to meet|failed to meet) (?:its |the )?primary endpoint|"
    r"(?:misses|missed) (?:earnings|profit|revenue|eps) (?:estimates|expectations)|"
    r"(?:sees? )?(?:margins?|margin guidance) (?:at |near )(?:the )?low end)\b", re.I)


def display_impact(row, shown, stored):
    """Never persist this label or use it for routing, publication or trading."""
    from news_direction_routing import _tickers
    from news_pipeline import (AMBIGUOUS_TICKER_WORDS, VERIFIED_COMPANY_ALIASES,
                               WATCHLIST_COMPANY_ALIASES, _loads, _normal_title)
    from news_quality import unvetoed_public_flow

    if stored not in (None, 'unclear') or not unvetoed_public_flow():
        return stored
    verified = _tickers(_loads(row.get('verified_tickers_json'), []))
    if len(shown) != 1 or shown != verified or row.get('scope') not in ('universe', 'watchlist'):
        return stored
    title = ' '.join(str(row.get('title') or '').split())
    if not title or len(title) > 500 or _UNCERTAIN.search(title) or ';' in title:
        return stored
    up, down = _POSITIVE.search(title), _NEGATIVE.search(title)
    if not up and not down:
        return stored
    first = min(m.start() for m in (up, down) if m)
    lead = title[:first].strip(' :*-')
    ticker = next(iter(shown))
    # Bind the actor immediately before the action, not a ticker in a footer.
    symbol = re.escape(ticker)
    explicit = re.fullmatch(rf"(?:.{{1,80}} )?\((?:[A-Z]+:)?{symbol}\)|\${symbol}", lead)
    company = str(row.get('company') or '').strip()
    aliases = {*VERIFIED_COMPANY_ALIASES.get(ticker, ()), *WATCHLIST_COMPANY_ALIASES.get(ticker, ())}
    if ticker not in AMBIGUOUS_TICKER_WORDS:
        aliases.add(ticker)
    if company and company.casefold() != ticker.casefold():
        aliases.add(company)
    named = bool(lead) and any(_normal_title(lead) == _normal_title(alias) for alias in aliases)
    if not (explicit or named) or re.search(r'[;:&,]|\b(?:and|after|as|says|vs|on|for)\b', lead, re.I):
        return stored
    if up and re.search(r'\b(?:misses|missed|cuts|losses|rejection|failed|fails|lowers|fall|falls|declines)\b', title, re.I):
        return 'mixed'
    if down and re.search(r'\b(?:beats|raises|gains|wins|rises|jumps|surges)\b', title, re.I):
        return 'mixed'
    if (up and down) or re.search(r'\b(?:shares?|stock) (?:rises?|falls?|drops?|jumps?|surges?)\b', title, re.I):
        return 'mixed'
    return 'positive' if up else 'negative'
