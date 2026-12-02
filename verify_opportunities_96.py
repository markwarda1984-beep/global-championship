"""Verify actual published opportunity bytes and bounded API retrieval."""
import argparse
import hashlib
import json
import os
import requests


def verify(ref,session=None):
    session=session or requests.Session()
    token=os.getenv('GH_TOKEN')
    headers={'Accept':'application/vnd.github.raw+json'}
    if token:headers['Authorization']='Bearer '+token
    base='https://api.github.com/repos/markwarda1984-beep/global-championship/contents/'
    def fetch(path):
        r=session.get(base+path,params={'ref':ref},headers=headers,timeout=30);r.raise_for_status();return r.content
    manifest=json.loads(fetch('reports/opportunities/manifest.json'))
    assert manifest['orders_enabled'] is False and manifest['orders_generated']==0
    verified={}
    for entry in manifest['files']:
        raw=fetch(entry['path']);assert len(raw)==entry['bytes']<100000
        assert hashlib.sha256(raw).hexdigest()==entry['sha256']
        obj=json.loads(raw);assert obj['orders_enabled'] is False and obj['orders_generated']==0
        assert obj['valuation_completion_required'] is False
        verified[entry['path']]=obj
        for row in obj.get('candidates',[]):
            assert row.get('buy_signal') is not True and row.get('orders_enabled') is not True
            decision=row.get('decision')
            if isinstance(decision,dict):assert decision.get('orders_enabled') is not True
            elif decision is not None:assert isinstance(decision,str)
    for path,obj in verified.items():
        if not obj.get('parts'):continue
        prefix=path.rsplit('/',1)[0]+'/'
        parts=obj['parts'];assert len(parts)==len(set(parts))
        assert all(prefix+p in verified for p in parts)
        assert sum(len(verified[prefix+p].get('candidates',verified[prefix+p].get('events',verified[prefix+p].get('leads',verified[prefix+p].get('companies',verified[prefix+p].get('audits',[])))))) for p in parts)==obj['record_count'],path
    print('Verified actual published independent opportunity outputs:',len(manifest['files']))
    return manifest


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--ref',default='main');args=p.parse_args();verify(args.ref)
