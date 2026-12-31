"""Read-only scoring worker. Only the parent reads labels and writes a new report."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture_public_shadow import FEEDS, INSTITUTIONS, git, sha, freeze, isolate, utc
import json
import subprocess


def predict(rows):
    isolate()
    from shadow_batch import Sample, Input, evaluate, instant
    from event_shadow import proposals
    from news_macro_routing import is_macro_story
    from datetime import timedelta
    times={r['key']:r['received'] for r in rows}
    # Snapshot identity stays fixed as wall time advances. Check age separately.
    start=min(instant(t) for t in times.values()) - timedelta(seconds=90)
    samples = [Sample(r['key'],'observed',r['title'],r['excerpt'],provider=r['provider'],
                      published=r['published'],url=r.get('url',''),
                      original_publisher=next((p for n,p,_ in FEEDS+INSTITUTIONS if n==r['provider']),''),
                      source_kind='headline_summary') for r in rows]
    # Diagnostic only; no source age gate here. Do not simulate early arrival.
    decisions = evaluate(samples)
    predictions = {}
    receipts = set()
    for s in sorted(samples, key=lambda x:(times[x.key],x.key)):
        seen, pub = instant(times[s.key]), instant(s.published)
        age = (seen-pub).total_seconds() if pub and seen else None
        d = decisions[s.key]
        # This explicitly measures eligibility within the 90s goal. It does not
        # model publication or set any production threshold.
        if age is not None and 0 <= age <= 90:
            picks, why = proposals([Input(s,times[s.key])], cutoff=start.isoformat(),
                                   as_of=times[s.key],receipts=receipts,compare_unit_forms=True)
        else:
            picks, why = {}, {s.key:'outside_or_unknown_window'}
        receipts.update(picks)
        row = dict(title=s.title,provider=s.provider,source_facts_json=json.dumps({'source_excerpt':s.excerpt}))
        predictions[s.key] = dict(age_s=age,source=d['source'], baseline=d['baseline'], candidate=d['candidate'],
            reason=d['reason'],baseline_reason=d['baseline_reason'],macro=is_macro_story(row),
            within90=bool(picks),reject=why.get(s.key),tokens=sorted(picks))
    return predictions


def score(folder, label_sha):
    start=utc()
    manifest=(folder/'manifest.json').read_bytes()
    run=json.loads(manifest)
    rows=[]
    for s in run['sources']:
        if s.get('error'):
            continue
        if s['provider'] not in {f[0] for f in FEEDS+INSTITUTIONS}:
            raise ValueError('provider')
        raw=(folder/(s['provider']+'.json')).read_bytes()
        if sha(raw)!=s['digest']:
            raise ValueError('source modified')
        rows.extend(json.loads(raw))
    raw=(folder/'labels.json').read_bytes()
    if sha(raw)!=label_sha:
        raise ValueError('label mismatch')
    labels=json.loads(raw)
    by_id={v['key']: v for v in labels}
    keys={r['key'] for r in rows}
    if not keys or set(by_id)!=keys or len(keys)!=len(labels) or len(keys)!=len(rows):
        raise ValueError('incomplete or duplicate cohort')
    for label in labels:
        if not label['event'] or (label['relevant'] is not None and type(label['relevant'])!=bool):
            raise ValueError('label type')
    if git('status','--porcelain','--untracked-files=no'):
        raise ValueError('uncommitted changes')
    rev=git('rev-parse','HEAD')
    child=subprocess.run([sys.executable,'-I','-B',__file__,'--predict'],input=json.dumps(rows).encode(),
                         stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
    if child.returncode:
        raise RuntimeError('prediction failed: '+child.stderr.decode().splitlines()[-1][:100])
    estimates=json.loads(child.stdout)
    if keys!=set(estimates) or rev!=git('rev-parse','HEAD'):
        raise RuntimeError('cohort or revision changed')
    labels_by_event={}
    for v in labels:
        if labels_by_event.setdefault(v['event'],v['relevant'])!=v['relevant']:
            raise ValueError('conflicting labels')
    def tally(kind):
        relevant={e for e,v in labels_by_event.items() if v is True}
        chosen=[by_id[k]['event'] for k,r in estimates.items() if r[kind] and by_id[k]['relevant'] is not None]
        total=set(chosen)
        hits=len(total & relevant)
        return dict(relevant=len(relevant),selected=len(chosen),missed=sorted(relevant-total),hits=hits,
                    recall=hits/len(relevant) if relevant else None,selection_precision=hits/len(total) if total else None,
                    duplicated=len(chosen)-len(total),unknown_selected=sum(
                        r[kind] and by_id[k]['relevant'] is None for k,r in estimates.items()))
    metrics={k:tally(k) for k in ('baseline','candidate','within90')}
    ages=[v['age_s'] for v in estimates.values() if v['age_s'] is not None and v['age_s']>=0]
    stats=dict(rows=len(rows),fresh90=sum(a<=90 for a in ages),youngest_seconds=min(ages,default=None),
               unknown=sum(x['relevant'] is None for x in labels),metrics=metrics)
    evidence=dict(started=start,finished=utc(),scope='external snapshot; age is not dispatch latency',
        capture=run['head'],manifest_sha=sha(manifest),labels_sha=label_sha,
        revision=rev,tree=git('rev-parse','HEAD^{tree}'),stats=stats,observations=estimates,
        pipeline_gate=False,factual_precision=None,dispatch_latency=None)
    path=folder/('score-'+rev+'.json')
    print(path, freeze(path,evidence))
    print(json.dumps(stats))


if __name__=='__main__':
    if sys.argv[1]=='--predict':
        rows=json.load(sys.stdin)
        print(json.dumps(predict(rows)))
    else:
        score(Path(sys.argv[1]),sys.argv[2])
