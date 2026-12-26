"""News-feed-only Yahoo adapter; scanner/final-review input remains unchanged."""
import re
import time
from datetime import datetime, timezone
import requests


def fetch_news(ticker, company, max_age_hours, *, issuer_tickers=None):
    from stock_scanner import YAHOO_SEARCH_URL, USER_AGENT
    session=requests.Session();session.trust_env=False
    with session:
        response=session.get(YAHOO_SEARCH_URL,params={'q':ticker,'quotesCount':1,'newsCount':10},
                             headers={'User-Agent':USER_AGENT},timeout=20)
        response.raise_for_status()
        return normalize_news(response.json(),ticker,company,max_age_hours,time.time(), issuer_tickers=issuer_tickers)


def normalize_news(payload,ticker,company,max_age_hours,at, *, issuer_tickers=None):
    items=[]
    symbols=set(issuer_tickers or (ticker,))
    for row in payload.get('news') or []:
        try:published=int(row['providerPublishTime'])
        except (KeyError,TypeError,ValueError):continue
        related=[str(v).upper().replace('.','-') for v in row.get('relatedTickers') or []]
        link,title=str(row.get('link') or ''),str(row.get('title') or '').strip()
        if not title or not link.startswith('https://') or symbols.isdisjoint(related):continue
        age=(at-published)/3600
        if age<-.1 or age>max_age_hours:continue
        company_words={v.lower() for v in re.findall(r'[A-Za-z]{3,}',company)}
        company_match=bool(company_words.intersection(re.findall(r'[a-z]{3,}',title.lower())))
        relevance=min(1.0,.65+(.2 if company_match else 0)+.15*max(0,1-age/max_age_hours))
        item={'title':title[:300],'publisher':str(row.get('publisher') or 'Yahoo Finance')[:100],
              'url':link,'published_at':datetime.fromtimestamp(published,timezone.utc).isoformat(),
              'age_hours':round(age,2),'relevance':round(relevance,3),
              'provider_tickers':related,'tickers':related}
        nested = row.get('content')
        candidates = [row.get('summary'), row.get('description')]
        # Nested cards can refer to another article. Never borrow their summary.
        if isinstance(nested, dict) and nested.get('title') == title:
            canonical = nested.get('canonicalUrl')
            canonical = canonical.get('url') if isinstance(canonical, dict) else None
            outer_id, inner_id = row.get('uuid'), nested.get('id')
            id_match = bool(isinstance(outer_id, str) and outer_id and outer_id == inner_id)
            url_match = bool(isinstance(canonical, str) and canonical and canonical == link)
            id_conflict = (bool(outer_id and inner_id and outer_id != inner_id)
                           or any(value is not None and not isinstance(value, str)
                                  for value in (outer_id, inner_id)))
            url_conflict = bool(canonical and canonical != link)
            # A matching URL must not override conflicting article IDs (or vice
            # versa). Missing secondary metadata is okay only with another match.
            if (id_match or url_match) and not (id_conflict or url_conflict):
                candidates.extend((nested.get('summary'), nested.get('description')))
        for value in candidates:
            if isinstance(value, str) and value.strip() and value.strip() != title:
                item['source_excerpt'] = value.strip()[:2000]
                break
        items.append(item)
    items.sort(key=lambda v:v['published_at'],reverse=True)
    return items[:5]
