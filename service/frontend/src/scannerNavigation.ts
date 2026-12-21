import { preserveMiniApp } from './telegramMiniApp'

/** Router-relative path. Link supplies the deployment basename; no auth data is copied. */
export function scannerRecordPath(kind: 'signal'|'trade', id: unknown, history: boolean, search: string) {
  if (!/^[1-9]\d*$/.test(String(id))) return null
  return preserveMiniApp(`/market?tab=${history?'results':'signals'}`,search,`#${kind}-${id}`) +
    (new URLSearchParams(search).get('miniapp')==='1'?'':`#${kind}-${id}`)
}

/** A filled signal is displayed inside its main trade, not the signal history. */
export function linkedScannerRecordPath(kind: 'signal'|'trade', id: unknown, rows: {
  open: {id?: unknown, signal_id?: unknown}[],
  closed: {id?: unknown, signal_id?: unknown}[],
  history: {id?: unknown}[],
}, search: string) {
  if (!/^[1-9]\d*$/.test(String(id))) return null
  const sameId = (candidate: unknown) => String(candidate) === String(id)
  if (kind === 'signal') {
    const openTrade = rows.open.find(t => sameId(t.signal_id))
    if (openTrade) return scannerRecordPath('trade', openTrade.id, false, search)
    const closedTrade = rows.closed.find(t => sameId(t.signal_id))
    if (closedTrade) return scannerRecordPath('trade', closedTrade.id, true, search)
    return scannerRecordPath('signal', id, rows.history.some(s => sameId(s.id)), search)
  }
  return scannerRecordPath('trade', id, !rows.open.some(t => sameId(t.id)), search)
}

export function revealScannerRecord(hash: string, doc: Document = document): boolean {
  if (!/^#(?:signal|trade)-[1-9]\d*$/.test(hash)) return false
  const node=doc.getElementById(hash.slice(1))
  if(!node)return false
  for(let parent:HTMLElement|null=node;parent;parent=parent.parentElement) {
    if(parent.tagName==='DETAILS')(parent as HTMLDetailsElement).open=true
  }
  node.setAttribute('tabindex','-1')
  node.scrollIntoView({behavior:'auto',block:'start'})
  node.focus({preventScroll:true})
  return true
}
