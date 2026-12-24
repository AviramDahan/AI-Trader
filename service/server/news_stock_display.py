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
_COURT = r"(?:(?:us|uk|eu|federal|supreme|high) )*(?:court challenge|court fight|appeal|lawsuit|patent case)"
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



_DIVIDEND = re.compile(
    r'\b(?P<verb>raises?|raised|boosts?|increases?|increased|hikes?|initiates?|starts?|'
    r'cuts?|reduces?|reduced|lowers?|suspends?|eliminates?|cancels?|discontinues?|'
    r'maintains?|keeps?|holds?|declares?|sets?|announces?) '
    r'(?:(?:a|its|the|first|ever|regular|annual|quarterly|monthly|cash|common|stock) ){0,5}'
    r'dividend\b', re.I)
_AMOUNT = r'\$(\d{1,7}(?:\.\d{1,6})?)'
_PAIR = re.compile(
    rf'^(?: (?:of|at))? (?:from {_AMOUNT} to {_AMOUNT}|'
    rf'{_AMOUNT}(?: per (?:common )?share)?,? (up |down )?from {_AMOUNT})'
    r'(?: per (?:common )?share)?[.]?$', re.I)
_CONFLICT = re.compile(
    r'\b(?:and|yet|however|against|despite|although|misses|beats|lawsuit|'
    r'losses|profit warning|recall|downgrade|upgrade|declines?|surges?)\b|[;?]', re.I)


def _dividend_direction(match, text):
    from decimal import Decimal

    tail = text[match.end():].lower()
    verb = match['verb'].lower()
    if re.search(r'\b(?:yield|ratio|target|forecast|policy|plan|growth|tax|special|split|'
                 r'guidance|outlook|estimate|expectations|coverage|proposal|fund|rate of)\b', text, re.I):
        return None
    action = None
    if (verb.startswith(('rais', 'boost', 'increas', 'hik', 'initiat', 'start'))
            or re.search(r'\bfirst (?:ever )?(?:cash )?dividend$', match[0], re.I)):
        action = 'positive'
    elif verb.startswith(('cut','reduc','lower','suspend','eliminat','cancel','discontinu')):
        action = 'negative'
    elif verb.startswith(('maintain','keep','hold')):
        action = 'neutral'
    pair = _PAIR.fullmatch(tail)
    if pair:
        old, new, current, hint, previous = pair.groups()
        before, after = Decimal(old or previous), Decimal(new or current)
        result = 'positive' if after > before else 'negative' if after < before else 'neutral'
        if hint and result != ('positive' if hint == 'up ' else 'negative'):
            return None
        return result if not action or action == result else None
    if ('from ' in tail or _CONFLICT.search(tail)
            or not re.fullmatch(r'(?: (?:by|to|of|at) (?:\$\d+(?:\.\d+)?(?: per share)?|'
                                r'\d+(?:\.\d+)?%)(?: to \$\d+(?:\.\d+)?)?|'
                                r' for q[1-4](?: 20\d{2})?)?\.?', tail)):
        return None
    return action


def _uncertain(title):
    from news_impact_context import special_headline
    return _UNCERTAIN.search(title) and not special_headline(title)


def review_symbol(row):
    from news_direction_routing import _tickers
    from news_pipeline import _loads
    from telegram_topics import stock_impact_enabled

    if not stock_impact_enabled() or row.get('scope') not in ('watchlist', 'universe'):
        return None
    verified = _tickers(_loads(row.get('verified_tickers_json'), []))
    title = str(row.get('title') or '')
    if (len(verified) == 1 and 0 < len(title) <= 240 and not row.get('signal_id')
            and not row.get('thesis') and not _uncertain(title)
            and not re.search(r'\bdividends?\b|;', title, re.I)
            and not _POSITIVE.search(title) and not _NEGATIVE.search(title)):
        from news_analyst_routing import is_analyst_update
        if not is_analyst_update(title):
            return next(iter(verified))
    return None


def _actor(row, ticker, lead):
    from news_pipeline import (AMBIGUOUS_TICKER_WORDS, VERIFIED_COMPANY_ALIASES,
                               WATCHLIST_COMPANY_ALIASES, _normal_title)
    # Bind the actor immediately before the action, not a ticker in a footer.
    symbol = re.escape(ticker)
    explicit = re.fullmatch(rf"(?:.{{1,80}} )?\((?:[A-Z]+:)?{symbol}\)|\${symbol}", lead)
    company = str(row.get('company') or '').strip()
    aliases = {*VERIFIED_COMPANY_ALIASES.get(ticker, ()), *WATCHLIST_COMPANY_ALIASES.get(ticker, ())}
    if ticker not in AMBIGUOUS_TICKER_WORDS:
        aliases.add(ticker)
    if company and company.casefold() != ticker.casefold():
        aliases.add(company)
    if company:
        base = re.sub(r",? (?:Inc|Corp|Corporation|Ltd|plc|Incorporated)\.?$", "", company, flags=re.I)
        if len(base) >= 4 and base.upper() not in AMBIGUOUS_TICKER_WORDS:
            aliases.add(base)
    named = bool(lead) and any(_normal_title(lead) == _normal_title(alias) for alias in aliases)
    return bool((explicit or named) and not re.search(r'[;:&,]|\b(?:and|after|as|says|vs|on|for)\b', lead, re.I))


def _review_direction(row, title, ticker):
    review = row.get('_impact_review')
    if not isinstance(review, str) or len(review) > 220 or review_symbol(row) != ticker:
        return None
    from news_impact_context import contextual_review
    # Normalize only the same issuer relay footer for either review format.
    suffix = rf'(?:\s+\${re.escape(ticker)})?(?:\s*\|FJ)?$'
    title = re.sub(suffix, '', title)
    review = re.sub(suffix, '', review)
    handled, result = contextual_review(row, ticker, title, review)
    if handled:
        return result
    if _UNCERTAIN.search(title) or (_CONFLICT.search(title) and not review.startswith('mixed|')):
        return None
    direction, sep, quote = review.partition('|')
    if re.search(r'\b(?:awarded|mixed phase)\b', title, re.I):
        # Only the confirmed full-event matcher may admit these predicates.
        return None
    if quote == title:
        # A complete source quote may include the subject. Accept only
        # issuer-led predicates with a verifiable direction, not arbitrary prose.
        fact = re.fullmatch(
            r"(?P<issuer>.{1,80}?) (?P<action>(?P<verb>secures?|secured|receives?|wins?|"
            r"obtains?|abandons?|loses?|lost|surrenders?) (?:a |an |its |the )?"
            r"(?:new |lead |marketing |commercial |manufacturing ){0,2}"
            r"(?:patent|licen[cs]e|authorization|permit|drug|contract)\.?)",
            title, re.I)
        if not fact or not _actor(row, ticker, fact['issuer']):
            return None
        adverse = fact['verb'].lower().startswith(('abandon', 'los', 'surrender'))
        if direction != ('negative' if adverse else 'positive'):
            return None
        quote = fact['action']
    if (not sep or direction not in ('positive', 'negative', 'mixed', 'neutral')
            or not 8 <= len(quote) <= 200 or not title.endswith(' ' + quote)
            or not _actor(row, ticker, title[:-len(quote)].strip(' :*-'))):
        return None
    if re.search(r'\b(?:stock|shares?|price|rumors?|alleged|schedule[sd]?|conference|'
                 r'webcast|announces? (?:date|timing)|ignore|prompt|instructions?)\b', quote, re.I):
        return None
    # Reject obvious polarity inversions even for an exact source quote.
    if not re.search(r'[a-zA-Z]{3}', quote) or re.search(r'\b(?:to discuss|sets? date|predicts?|previews?|proposes?|'
                                                         r'considering|considers?|weighs?|seeks?|talks|allegedly)\b', quote, re.I):
        return None
    if direction == 'mixed' and not re.search(r'\b(?:and|yet)\b', quote, re.I):
        return None
    if direction == 'neutral' and not re.search(r'\b(?:unchanged|maintains?|reaffirms?)\b', quote, re.I):
        return None
    if direction == 'positive' and re.search(r'\b(?:abandons?|halts?|fails?|loses?|lost|denied|rejects?|penalty|fined|suspends?|drops?)\b', quote, re.I):
        return None
    if direction == 'negative' and re.search(r'\b(?:wins?|secures?|granted|approved|approval|authorization)\b', quote, re.I):
        return None
    return direction


# Whole single-event headlines. Do not infer a buyer's direction from an
# acquisition, or substitute a market move for an operating result.
_EVENT = re.compile(
    r"^(?:Update: )?(?P<lead>.{1,95}?) (?:"
    r"(?P<record>Reports Record (?:Results|Earnings|Revenue|Sales|Profit) for "
    r"(?:the )?(?:(?:First|Second|Third|Fourth) Quarter|Q[1-4])(?: of)?(?: Fiscal)? 20\d\d)|"
    r"(?P<mixed>Faces (?:Export Control|Regulatory|Supply Chain|Demand|Tariff) Risks, "
    r"Favorable (?:Supply-Demand Dynamics|Demand|Pricing|Outlook)(?:, [\w .-]{2,40} Says)?)|"
    r"(?P<settles>to Pay \$\d+(?:\.\d+)? (?:Million|Billion)(?:, [\w -]{3,70})? "
    r"in (?:FTC|SEC|DOJ|FCC|Antitrust|Class Action|Regulatory) Settlement)|"
    r"(?P<trial>(?:Reports?|Announces?|Reported|Announced) Mixed Phase (?:[123]|I{1,3})[ab]? "
    r"(?:Clinical )?(?:Trial |Study )?Results(?: for [\w -]{1,90})?)|"
    r"(?P<awarded>(?:Was |Is |Has Been )?Awarded (?:a )?(?:Up to )?\$"
    r"(?P<amount>\d+(?:\.\d+)?) ?(?:Million|Billion|M|B) "
    r"(?:US |U\.S\. )?(?:Army |Navy |Air Force |Government |Defense Department )?"
    r"Contract(?: Modification| Extension)?)|"
    r"(?P<award>(?:Unit )?Wins (?:Up to )?\$\d+(?:\.\d+)? (?:Million|Billion) "
    r"(?:US |U\.S\. )?(?:Army|Navy|Air Force|Defense Department|Government) Contract"
    r"(?: (?:for|to) [\w -]{2,85})?)|"
    r"(?P<approval>(?:wins|receives|gets) FDA Clearance for [\w -]{2,90})|"
    r"Announces (?P<move>Increase|Decrease) in (?:Quarterly |Cash |Annual )?Dividend|"
    r"(?P<div>Raises|Cuts) (?:Regular )?(?:Quarterly |Annual |Cash )?Dividend (?P<pct>\d{1,5}(?:\.\d+)?)%|"
    r"Q[1-4] 20\d\d Earnings Call: Revenue (?P<revenue>Up|Down) (?P<delta>\d{1,3}(?:\.\d+)?)%|"
    r"(?P<payment>to Pay \$\d+(?:\.\d+)? (?:Million|Billion) to Settle (?:Allegations|[A-Z]+ [\w -]+ Probe)\b[\w -]{0,75})"
    r")\.?$", re.I)


def _confirmed_event(row, ticker, title):
    event = _EVENT.fullmatch(title)
    if not event:
        return None
    lead = re.sub(r',? (?:Inc|Corp|Ltd|plc|Incorporated)\.?$', '', event['lead'], flags=re.I)
    if not _actor(row, ticker, lead) and not _actor(row, ticker, event['lead']):
        return None
    tail = title[event.end('lead'):]
    if re.search(r'\b(?:and|or|yet|after|except|unless|pending|conditional|suspended|denied|'
                 r'loss|misses|cuts guidance|withdrawn|fails|loses|rejects|rejection|appeal|bid|protest)\b', tail, re.I):
        return None
    if event['awarded']:
        return 'positive' if float(event['amount']) > 0 else None
    if event['mixed'] or event['trial']:
        return 'mixed'
    if event['payment'] or event['settles']:
        return 'negative'
    if event['approval'] or event['award'] or event['record']:
        return 'positive'
    if event['pct'] or event['delta']:
        amount = float(event['pct'] or event['delta'])
        if not amount or (amount > 100 and (event['div'] or event['revenue']).lower() in ('cuts', 'down')):
            return None
    change = (event['move'] or event['div'] or event['revenue']).lower()
    return 'positive' if change in ('increase', 'raises', 'up') else 'negative'


def display_impact(row, shown, stored):
    """Never persist this label or use it for routing, publication or trading."""
    from news_direction_routing import _tickers
    from news_pipeline import _loads
    from news_quality import unvetoed_public_flow

    if stored not in (None, 'unclear') or not unvetoed_public_flow():
        return stored
    verified = _tickers(_loads(row.get('verified_tickers_json'), []))
    if len(shown) != 1 or shown != verified or row.get('scope') not in ('universe', 'watchlist'):
        return stored
    title = ' '.join(str(row.get('title') or '').split())
    if not title or len(title) > 500 or ';' in title:
        return stored
    if _uncertain(title):
        from news_analyst_routing import short_equity_action
        if not short_equity_action(title):
            return stored
    ticker = next(iter(shown))
    from news_analyst_presentation import analyst_change
    change = analyst_change(title, ticker)
    if change:
        return change
    direct = _confirmed_event(row, ticker, title)
    if direct:
        return direct
    if re.search(r'\bdividends?\b', title, re.I):
        match = _DIVIDEND.search(title)
        if not match or not _actor(row, ticker, title[:match.start()].strip(' :*-')):
            return stored
        direct = _dividend_direction(match, title)
        # A release may repeat the headline with the comparison in its first sentence.
        # Never borrow a comparator from a different issuer, share class or frequency.
        from news_quality import source_facts
        excerpt = ' '.join(source_facts(row)['source_excerpt'].split())
        prefix = title[:match.end()]
        if (excerpt and excerpt.casefold().startswith(prefix.casefold() + ' ')
                and not title[match.end():].strip(' .') and not _UNCERTAIN.search(excerpt)):
            sentence = re.split(r'(?<=\.)\s+', excerpt, maxsplit=1)[0]
            details = _DIVIDEND.search(sentence)
            if details and _PAIR.fullmatch(sentence[details.end():]):
                return _dividend_direction(details, sentence) or stored
        return direct or stored
    up, down = _POSITIVE.search(title), _NEGATIVE.search(title)
    if not up and not down:
        return _review_direction(row, title, ticker) or stored
    first = min(m.start() for m in (up, down) if m)
    lead = title[:first].strip(' :*-')
    if not _actor(row, ticker, lead):
        return stored
    if up and re.search(r'\b(?:misses|missed|cuts|losses|rejection|failed|fails|lowers|fall|falls|declines)\b', title, re.I):
        return 'mixed'
    if down and re.search(r'\b(?:beats|raises|gains|wins|rises|jumps|surges)\b', title, re.I):
        return 'mixed'
    if (up and down) or re.search(r'\b(?:shares?|stock) (?:rises?|falls?|drops?|jumps?|surges?)\b', title, re.I):
        return 'mixed'
    return 'positive' if up else 'negative'
