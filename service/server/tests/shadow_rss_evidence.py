"""Evidence for the offline RSS review stage, never a freshness override."""
from datetime import date
import re

# These are the capture adapter's existing source contracts, not configurable
# author strings, text matches, forwarded posts or inferred source identities.
_FROM = {'federal_reserve': 'central_bank', 'bea': 'statistics', 'eia': 'energy',
         'bbc_business': 'publisher'}
_HEDGE = re.compile(r"\b(?:not|no|never|may(?! \d)|could|might|would|if|denies|denied|"
                    r"unconfirmed|allegedly|rumou?rs?|expected|previously|forecast\w*|"
                    r"propos\w*|correction|corrected|retract\w*|preview|delayed|"
                    r"past|ago|last year|disput\w*|falsely|incorrect\w*|hypothetical|estimates?)\b|[?]", re.I)
_MINUTES = re.compile(
    r"Minutes of (?:the )?(?P<body>[A-Z][A-Za-z -]{2,62}(?:Committee|Board|Council))"
    r"(?: meeting)?, (?P<month>[A-Z][a-z]+) (?P<start>\d{1,2})(?:[-–](?P<end>\d{1,2}))?, (?P<year>20\d\d)")
_QUARTER = re.compile(r"\b(1st|2nd|3rd|4th|first|second|third|fourth)[ -]quarter (?:of )?(20\d\d)\b", re.I)
_NUMBERS = {'first':1,'second':2,'third':3,'fourth':4}
_INCIDENT = re.compile(
    r"(?P<actor>[A-Z][\w&.'’ -]{0,72}) (?:says|confirms|discloses) (?:that )?"
    r"(?:(?P<incident>cyber[ -]?attack|data breach|ransomware attack) cost (?:it )?"
    r"(?P<amount>[$€£]\d+(?:\.\d+)? ?(?:m|bn|million|billion))|"
    r"(?P<asset>[\w -]{1,46}(?:code|records|files|data|secrets)) (?:was |were )?"
    r"(?:stolen|exposed|leaked) (?:in|during) [\w -]{0,25}(?:hack|breach|cyberattack))\.?")
_CYBER = re.compile(r'\b(?:hackers?|hacked|breach|cyber[ -]?attacks?|ransomware)\b',re.I)


def periods(text):
    return {(int(year),_NUMBERS.get(q.lower()) or int(q[0])) for q,year in _QUARTER.findall(text)}


def rss_evidence(s, published):
    role = _FROM.get(s.provider)
    from shadow_release_evidence import legal_evidence
    if legal := legal_evidence(s,published):
        return legal
    if not role or s.topic!='market_news' or s.watched or not published or len(s.title)>360 or len(s.excerpt)>=2000:
        return None
    title, body = (' '.join(t.split()) for t in (s.title, s.excerpt))
    if _HEDGE.search(title+' '+body):
        return None
    if role=='publisher':
        m = _INCIDENT.fullmatch(title)
        if not m or body in ('',title) or not _CYBER.search(body):
            return None
        if re.search(r'\b(?:analyst|expert|reporter|source|columnist|critic)s?\b',m['actor'],re.I):
            return None
        if re.search(r'[$€£]\d|\b(?:denial|false|hoax|unrelated|in 20\d\d|ruled? out|'
                     r'refut\w*|reject\w*|contradict\w*|without|untrue|never|unaffected|'
                     r'unfounded|unsubstantiated|inaccurate|didn[’\x27]t|wasn[’\x27]t)\b',body,re.I):
            return None
        return 'attributed_security_incident', dict(assertion=title, attribution='reported_speech',
                                                    **m.groupdict())
    if role=='central_bank' and body in ('',title) and (m:=_MINUTES.fullmatch(title)):
        import calendar
        try:
            month=list(calendar.month_name).index(m['month'])
            first=date(int(m['year']),month,int(m['start']))
            end=first.replace(day=int(m['end'] or m['start']))
        except ValueError:
            return None
        if first<=end<=published.date():
            identity=(m['body'].casefold(),str(first),str(end))
            return 'official_minutes',dict(assertion=title,meeting_start=str(first),meeting_end=str(end),
                                           identity=identity)
        return None
    # A reporting period is not a release timestamp. Bind the opening
    # measurement to the same completed period and subject as the title.
    lead=re.split(r'(?<=\w)\. (?=[A-Z][a-z]{2})',body,maxsplit=1)[0]
    quarters=periods(title)
    if len(quarters)!=1 or quarters!=periods(lead):
        return None
    year,q=next(iter(quarters))
    if (year,q)>=(published.year,(published.month-1)//3+1):
        return None
    series = _QUARTER.sub('PERIOD',title)
    if role=='statistics' and re.fullmatch(
            r'U\.S\. (?:International Transactions(?: and Investment Position)?|Current Account), PERIOD',series):
        m=re.match(r'The U\.S\. current[- ]account (?:deficit|surplus) '
                   r'(?:resulting from international economic transactions )?'
                   r'(?:widened|narrowed|increased|decreased) by \$\d+(?:\.\d+)? (?:billion|million)'
                   r'(?:, or \d+(?:\.\d+)? percent,)? to \$\d+(?:\.\d+)? (?:billion|million) in the ',lead)
        if m and 'released today' in lead:
            return 'official_account_release',dict(assertion=lead,period=(year,q))
    if role=='energy':
        m=re.fullmatch(r'(?P<flow>[\w. -]{2,72} (?:exports to|imports from) [A-Z][\w -]{1,40}) '
                       r'hit (?:a )?record high in PERIOD',series)
        if m and re.match(re.escape(m['flow'])+r' averaged a record \d+(?:\.\d+)? '
                          r'(?:(?:million|billion|thousand) )?(?:cubic feet|barrels|tons) per day\b',lead):
            return 'official_record_flow',dict(assertion=lead,period=(year,q))
    return None
