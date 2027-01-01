"""Verify local or exact published snapshot, including every indexed file."""
import argparse
import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import requests

ROOT=Path(__file__).resolve().parent

def verify(ref=None, root=ROOT):
    def fetch(path):
        if not ref: return (root/path).read_bytes()
        r=requests.get('https://api.github.com/repos/markwarda1984-beep/global-championship/contents/'+path,
            params={'ref':ref},headers={'Authorization':'Bearer '+os.environ['GH_TOKEN']},timeout=30)
        r.raise_for_status();return base64.b64decode(r.json()['content'])
    manifest=json.loads(fetch('reports/global/manifest.json'))
    files=list(manifest['files'])
    for part in manifest.get('manifest_parts',[]):
        raw=fetch(part['path'])
        assert len(raw)==part['bytes']<100000
        assert hashlib.sha256(raw).hexdigest()==part['sha256']
        data=json.loads(raw)
        assert data['orders_enabled'] is False
        files.extend(data['files'])
    if 'file_count' in manifest:assert len(files)==manifest['file_count']
    assert len({f['path'] for f in files})==len(files)
    for f in files:
        raw=fetch(f['path'])
        assert len(raw)==f['bytes']<100000
        assert hashlib.sha256(raw).hexdigest()==f['sha256']
        assert json.loads(raw)['orders_enabled'] is False
    def rows(name):
        index=json.loads(fetch('reports/global/'+name+'.json'))
        records=[]
        for part in index['parts']: records.extend(json.loads(fetch('reports/global/'+part))['rows'])
        assert len(records)==index['record_count']
        assert len({r['ticker'] for r in records})==len(records)
        return records
    originals={r['ticker'] for r in csv.DictReader(fetch('watchlist.csv').decode('utf-8-sig').splitlines())}
    screen=rows('screen');detailed=rows('valuation_500');universe=rows('universe')
    assert originals<={r['ticker'] for r in screen}
    assert originals<={r['ticker'] for r in detailed}
    metrics=json.loads(fetch('reports/global/coverage.json'))
    assert metrics['screened_count']==len(screen)
    assert metrics['universe_count']==len(universe)
    assert metrics['price_retrieved']==sum(bool(r['quote'].get('price')) for r in screen)
    assert metrics['fresh_24h_count']==sum(bool(r['quote'].get('fresh_24h')) for r in screen)
    new_models=[r for r in detailed if (r.get('historical_model') or {}).get('counts_toward_supported_coverage')]
    assert metrics['new_supported_valuations']==len(new_models)
    for r in new_models:
        model=r['historical_model'];assert model['scenarios'] and model['entry_limit'] is None and model['buy_signal'] is False
        assert model['evidence_hash_sha256']==r['primary_research']['series']['evidence_hash_sha256']
    if 'supplemental_historical_recovery' in metrics:
        recovery=rows('valuation_recovery')
        assert not ({r['ticker'] for r in recovery if r['historical_model'].get('counts_toward_supported_coverage')} & {r['ticker'] for r in detailed})
        supported=[r for r in recovery if r['historical_model'].get('counts_toward_supported_coverage')]
        assert len(supported)==metrics['supplemental_historical_recovery']['current_supported']
        assert metrics['supported_historical_valuations_all_reviewed']==metrics['supported_historical_valuations']+len(supported)
        for r in supported:
            assert r['historical_model']['entry_limit'] is None and r['historical_model']['buy_signal'] is False
            assert r['historical_model']['evidence_hash_sha256']==r['primary_research']['series']['evidence_hash_sha256']
    print(json.dumps({k:metrics[k] for k in ('universe_count','screened_count','price_retrieved','price_retrieval_pct','fresh_24h_count','detailed_research_count','new_supported_valuations')},indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--published-ref');p.add_argument('--snapshot-root',type=Path,default=ROOT)
    a=p.parse_args();verify(a.published_ref,a.snapshot_root)
