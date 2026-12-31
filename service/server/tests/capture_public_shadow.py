"""One bounded off-host observation. No credentials, scheduler, database or delivery."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit
from urllib.request import build_opener, Request, HTTPRedirectHandler, ProxyHandler

ROOT = Path(__file__).resolve().parents[1]
FEEDS = (
    ('federal_reserve','Federal Reserve Board','https://www.federalreserve.gov/feeds/press_all.xml'),
    ('eia','US EIA','https://www.eia.gov/rss/todayinenergy.xml'),
    ('bea','US BEA','https://apps.bea.gov/rss/rss.xml'),
    ('bbc_business','BBC Business','https://feeds.bbci.co.uk/news/business/rss.xml'),
)
INSTITUTIONS = (
    ('ecb','European Central Bank','https://www.ecb.europa.eu/rss/press.html'),
    ('ftc','Federal Trade Commission','https://www.ftc.gov/feeds/press-release.xml'),
    ('bls','Bureau of Labor Statistics','https://www.bls.gov/feed/empsit.rss'),
)


def utc():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def sha(b):
    return sha256(b).hexdigest()


def git(*args):
    return subprocess.check_output(['git', *args],cwd=ROOT).decode().strip()


def freeze(path,obj):
    raw=json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2).encode()
    with path.open('xb') as out:
        out.write(raw)
    return sha(raw)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def capture(folder, *, offset=0, institutions=False):
    if offset not in (0, 6):
        raise ValueError('only initial or adjacent sample')
    if git('status','--porcelain','--untracked-files=no'):
        raise ValueError('uncommitted changes')
    start=utc()
    head=git('rev-parse','HEAD')
    out=folder/(start.replace(':','-')+'-'+head[:10])
    out.mkdir(parents=True,exist_ok=False)
    manifest=dict(scope='public-feed-snapshot-only',started=start,head=head,tree=git('rev-parse','HEAD^{tree}'),
                  script=sha(Path(__file__).read_bytes()),sources=[],samples_per_feed=6,offset=offset)
    opener=build_opener(ProxyHandler({}), NoRedirect())
    for provider,publisher,url in (INSTITUTIONS if institutions else FEEDS):
        meta=dict(provider=provider,url=url,requested=utc())
        manifest['sources'].append(meta)
        try:
            request=Request(url,headers={'User-Agent':'AI-Trader public RSS research (https://github.com/AviramDahan/AI-Trader)'})
            with opener.open(request,timeout=10) as response:
                raw=response.read(2000001)
                meta.update(received=utc(),status=response.status,server_date=response.headers.get('Date'),response_sha=sha(raw))
            if len(raw)>2000000 or b'<!ENTITY' in raw.upper() or b'<!DOCTYPE' in raw.upper():
                raise ValueError('unsafe or oversized feed')
            # Process untrusted public XML only in an isolated no-network child.
            worker = subprocess.run([sys.executable,'-I','-B',__file__,'--parse', provider],
                                    input=raw,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
            if worker.returncode:
                meta['error']='parser_failed'
                continue
            rows=json.loads(worker.stdout)
            meta.update(parsed=len(rows))
            samples=[]
            for row in rows[offset:offset+6]:
                link=urlsplit(row['url'])
                if link.scheme not in ('https','http') or link.username or not link.hostname:
                    continue
                source=link.scheme+'://'+link.hostname+link.path
                title=row['title']
                pub=row['published_at']
                key=sha(json.dumps([provider,source,pub,title,row['source_excerpt']]).encode())
                samples.append(dict(key=key,title=title,excerpt=row['source_excerpt'],url=source,
                                    provider=provider,published=pub,received=meta['received']))
            meta.update(selected=len(samples),digest=freeze(out/(provider+'.json'),samples))
        except Exception as exc:
            meta.update(error=type(exc).__name__,status=getattr(exc,'code',None))
    manifest.update(finished=utc())
    print(out,freeze(out/'manifest.json',manifest))
    print([(s['provider'],s.get('status'),s.get('selected'),s.get('error')) for s in manifest['sources']])


def isolate():
    def audit(event,args):
        if event.startswith(('socket.', 'subprocess.', 'sqlite3.', 'os.system','os.spawn','os.exec')):
            raise RuntimeError('offline worker')
        if event=='open' and (any(f in str(args[1]) for f in 'wax+') or args[2] & 3):
            raise RuntimeError('read-only worker')
    sys.addaudithook(audit)
    sys.path.insert(0,str(ROOT))
    sys.path.insert(0,str(ROOT/'tests'))


if __name__=='__main__':
    if sys.argv[1]=='--parse':
        isolate()
        from news_pipeline import _rss_items
        name=sys.argv[2]
        publisher=next(p for n,p,_ in FEEDS+INSTITUTIONS if n==name)
        items=_rss_items(sys.stdin.buffer.read(2000001),name,publisher,'market')
        print(json.dumps(items))
    else:
        if sys.argv[2:] not in ([], ['--adjacent'], ['--institutions']):
            raise ValueError('unknown sample')
        capture(Path(sys.argv[1]), offset=6 if '--adjacent' in sys.argv else 0,
                institutions='--institutions' in sys.argv)
