"""Recover the issuer's release from a verified Yahoo Finance syndication."""
import json
import re
from datetime import datetime, timedelta
from functools import lru_cache
from html.parser import HTMLParser
from time import monotonic
from urllib.parse import urlsplit

from .providers import ProviderFailure, Transport


HOST = 'finance.yahoo.com'
WIRES = {'business wire', 'globenewswire', 'pr newswire'}
SOURCE_KIND = 'verified_wire_release'
ARTICLE_PATH = re.compile(r'/(?:[a-z0-9-]+/)*[a-z0-9-]+\.html')
MILESTONE = re.compile(r'\b(?:validated|integrated|available now|production deployments?)\b', re.I)
COMMERCIAL_STATUS = re.compile(r'\b(?:available now|production deployments?)\b', re.I)


class ReleasePage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.metadata = []
        self.paragraphs = []
        self.depth = 0
        self.paragraph = None
        self.schema = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'script' and attrs.get('type') == 'application/ld+json':
            self.schema = []
        if tag == 'div':
            if self.depth or attrs.get('data-testid') == 'article-body':
                self.depth += 1
        if self.depth and tag == 'p':
            self.paragraph = []

    def handle_data(self, data):
        if self.schema is not None:
            self.schema.append(data)
        elif self.paragraph is not None:
            self.paragraph.append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self.schema is not None:
            self.metadata.append(''.join(self.schema))
            self.schema = None
        if tag == 'p' and self.paragraph is not None:
            self.paragraphs.append(' '.join(''.join(self.paragraph).split()))
            self.paragraph = None
        if tag == 'div' and self.depth:
            self.depth -= 1
            if not self.depth:
                self.paragraph = None


def release_excerpt(body, title, wire, published_at):
    page = ReleasePage()
    page.feed(body.decode('utf-8', errors='replace'))
    page.close()
    for raw in page.metadata:
        try:
            meta = json.loads(raw)
            byline = meta.get('provider') or meta.get('author') or {}
            published = datetime.fromisoformat(meta['datePublished'].replace('Z', '+00:00'))
            original = datetime.fromisoformat(published_at.replace('Z', '+00:00'))
            same_release = (meta.get('@type') == 'NewsArticle'
                and ' '.join(meta['headline'].split()).casefold() == ' '.join(title.split()).casefold()
                and byline.get('name', '').casefold() == wire
                and abs(published - original) <= timedelta(minutes=1))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if same_release:
            break
    else:
        return ''

    # Keep the lead, then give preference to paragraphs with deployment facts.
    # Exclude company boilerplate, disclaimers and related pages.
    paragraphs = []
    for paragraph in page.paragraphs:
        if re.match(r'^About\s|^Forward[- ]Looking Statements', paragraph, re.I):
            break
        if len(paragraph) >= 60 and paragraph not in paragraphs:
            paragraphs.append(paragraph)
    if not paragraphs:
        return ''
    selected = []
    room = 2000

    def priority(index):
        paragraph = paragraphs[index]
        return index != 0, not COMMERCIAL_STATUS.search(paragraph), not MILESTONE.search(paragraph), index

    for index in sorted(range(len(paragraphs)), key=priority):
        paragraph = paragraphs[index]
        if len(paragraph) < room:
            selected.append(index)
            room -= len(paragraph) + 1
    return '\n'.join(paragraphs[index] for index in sorted(selected))


@lru_cache(maxsize=256)
def _load(url, title, wire, published_at, cycle):
    try:
        response = Transport([HOST], timeout=4, max_bytes=2 * 1024 * 1024,
                             user_agent='Mozilla/5.0').request(url)
        return release_excerpt(response, title, wire, published_at)
    except (ProviderFailure, ValueError):
        return ''


def candidate(item):
    """Only follow the Yahoo article URL, never a link supplied by its HTML."""
    wire = item['publisher'].strip().casefold()
    if wire not in WIRES or item.get('source_excerpt') or not 0 <= item['age_hours'] < 4:
        return None
    try:
        url = urlsplit(item['url'])
    except ValueError:
        return None
    if url.scheme != 'https' or url.netloc.casefold() != HOST or not ARTICLE_PATH.fullmatch(url.path):
        return None
    return (f'https://{HOST}{url.path}', item['title'], wire, item['published_at'])


def load(key):
    return _load(*key, int(monotonic() // 1800))
