"""Match headline evidence before punctuation is lost in title normalization."""
import re
import time

_DASH = r"[-‐‑‒–—−]"
_EDGE = r"[\w&'’‐‑‒–—−-]"


def without_venue(text):
    """Mask only the venue in explicit listing syntax. Keep counterparties."""
    text = re.sub(r"(?i:\b(?:list(?:s|ed|ing)?|trad(?:es|ing|ed)|debut(?:s|ed)?)"
                  r"(?: (?:its|new|common|shares?|stock|adrs?)){0,4} on (?:the )?)"
                  r"[A-Z][\w.]*\b", " ", text)
    text = re.sub(rf"\b[A-Z][\w.]*{_DASH}(?i:listed)\b", " ", text)
    return re.sub(r"\b[A-Z][\w.]*\s*:\s*(?=[A-Z]{1,6}\s*\))", " ", text)


def explicit_symbol(symbol, title):
    # Avoid partial names (X-Ray), apostrophes (isn't) and initials (A.B.).
    token = re.escape(symbol)
    if re.search(rf"(?:\$|\(\s*(?:[A-Za-z]+:\s*)?){token}(?![\w‐‑‒–—−-])", title):
        return True
    if len(symbol) == 1:
        return bool(re.search(rf"(?<!{_EDGE})(?<!\w\.){token}(?!{_EDGE}|\.\w)"
                              r"(?=\s+(?i:shares?|stock|reports?|announces?|declares?|"
                              r"raises?|cuts?|gains?|falls?|rises?|beats?|misses?)\b|:)", title))
    return bool(re.search(rf"(?<!{_EDGE}){token}(?![\w‐‑‒–—−-])", title, re.I))


def compound_brand(company, title):
    # A geographic suffix in a legal name may be absent from the brand.
    # Require the entire distinctive hyphenated brand, never its first token.
    brand = re.fullmatch(rf"([A-Za-z0-9]+(?:{_DASH}[A-Za-z0-9]+)+)"
                         r"(?: [A-Z]{2})?(?:,? (?i:inc|corp|plc|ltd)\.?)?", company.strip())
    if not brand or len(brand[1]) < 5:
        return False
    pattern = _DASH.join(re.escape(part) for part in re.split(_DASH, brand[1]))
    return bool(re.search(rf"(?<!{_EDGE}){pattern}(?![\w‐‑‒–—−-])", title, re.I))


def display_names(names):
    """Resolve missing names only for existing candidates. Never refresh a feed."""
    missing = {t for t, name in names.items() if not name or name == t}
    if not missing:
        return
    import index_cache
    import stock_scanner as scanner

    cfg = scanner.settings()
    if not cfg.get("universe") or not cfg.get("universe_cache_ttl"):
        return
    ttl = min(cfg["universe_cache_ttl"], index_cache.MAX_AGE)
    matches = {t: set() for t in missing}
    for key, url in (("sp500", scanner.SP500_URL), ("nasdaq100", scanner.NASDAQ100_URL)):
        if key not in cfg["universe"]:
            continue
        part = index_cache.read_source(scanner.UNIVERSE_FILE, key, url, time.time(), ttl)
        if part:
            for symbol in missing.intersection(part["members"]):
                matches[symbol].add(part["members"][symbol]["company"])
    for symbol, labels in matches.items():
        if len(labels) == 1:
            names[symbol] = labels.pop()


def compound_subjects(item, queried, identities):
    """Resolve an isolated initial in a provider's compound issuer name.

    Only narrow provider candidates when a unique full brand leads the headline.
    A second issuer with separate evidence stays eligible.
    """
    from news_pipeline import _headline_verifies_ticker

    title = item["title"]
    related = item.get("provider_tickers") or []
    if queried not in related or len(related) < 2:
        return None
    lead = re.match(rf"^([A-Za-z]){_DASH}[A-Za-z0-9]+(?=\s|['’])", title)
    if not lead or lead[1].upper() not in related:
        return None
    names = {t: identities.get(t) or t for t in related}
    display_names(names)
    issuers = [t for t, name in names.items() if compound_brand(name, lead[0])]
    if len(issuers) != 1 or queried not in (issuers[0], lead[1].upper()):
        return None
    # Do not transfer a watchlist association from the queried initial.
    return issuers + [t for t, name in names.items() if t not in issuers
                      and _headline_verifies_ticker(t, name, title, watchlist=True)]


def ampersand_identity(company, alias, title):
    """Require the connector inside the matched legal name, not elsewhere."""
    words = alias.split()
    tokens = list(re.finditer(r"[a-z0-9]+", company, re.I))
    if [token[0].lower() for token in tokens[:len(words)]] != words:
        return False
    pattern = re.escape(words[0])
    for i, word in enumerate(words[1:], 1):
        between = company[tokens[i-1].end():tokens[i].start()]
        pattern += (r"\s*&\s*" if "&" in between else r"[\s.,-]+") + re.escape(word)
    return bool(re.search(rf"(?<!{_EDGE}){pattern}(?![\w‐‑‒–—−-])", title, re.I))
