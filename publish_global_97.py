"""Publish only the generated global snapshot over the current remote tree.

No reset, force push, rebase or replacement of issuer research/source files.
"""
import json
import subprocess
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parent

def publish(root=ROOT,remote='origin',branch='main',attempts=6):
    def git(*args,check=True,input=None):
        return subprocess.run(['git',*args],cwd=root,text=True,input=input,
            capture_output=True,check=check)
    for attempt in range(attempts):
        git('fetch',remote,branch)
        parent=git('rev-parse','FETCH_HEAD').stdout.strip()
        # Replace the index, never the working tree. All non-global paths come
        # directly from the remote tip, including concurrent completed research.
        git('read-tree',parent)
        git('add','-A','--','reports/global')
        if git('diff','--cached','--quiet',parent,check=False).returncode==0:
            commit=parent
        else:
            tree=git('write-tree').stdout.strip()
            commit=git('commit-tree',tree,'-p',parent,
                input='data: publish measured global screen [skip ci]\n').stdout.strip()
            result=git('push',remote,commit+':refs/heads/'+branch,check=False)
            if result.returncode:
                if attempt+1==attempts: raise RuntimeError('Concurrent publish retries exhausted: '+result.stderr[-1000:])
                time.sleep(2*(attempt+1));continue
        (root/'.git/global_publish_sha').write_text(commit+'\n')
        print(json.dumps({'published_commit':commit,'attempt':attempt+1,'scope':'reports/global only'}))
        return commit
    raise RuntimeError('No snapshot published')

if __name__=='__main__':publish()
