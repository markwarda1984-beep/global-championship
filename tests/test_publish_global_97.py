import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from publish_global_97 import publish

class PublishIsolation(unittest.TestCase):
    def test_concurrent_source_and_research_survive_snapshot_overlay(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp);remote=base/'remote.git';a=base/'a';b=base/'b'
            def git(root,*args):
                return subprocess.check_output(['git',*args],cwd=root,text=True,stderr=subprocess.DEVNULL).strip()
            git(base,'init','--bare',str(remote));git(base,'clone',str(remote),str(a))
            git(a,'checkout','-b','main')
            for path in (a,):
                git(path,'config','user.email','test@example.invalid');git(path,'config','user.name','Test')
            (a/'reports/global').mkdir(parents=True);(a/'reports/global/old.json').write_text('old')
            (a/'source.py').write_text('initial');(a/'reports/research.json').write_text('preserve')
            git(a,'add','.');git(a,'commit','-m','initial');git(a,'push','origin','main')
            git(base,'clone','--branch','main',str(remote),str(b))
            git(b,'config','user.email','test@example.invalid');git(b,'config','user.name','Test')
            (b/'source.py').write_text('concurrent source improvement');(b/'reports/research.json').write_text('completed research')
            git(b,'add','.');git(b,'commit','-m','concurrent completed work');git(b,'push','origin','main')
            (a/'reports/global/old.json').unlink();(a/'reports/global/new.json').write_text('measured')
            with contextlib.redirect_stdout(io.StringIO()): commit=publish(a)
            self.assertEqual(git(remote,'show',commit+':source.py'),'concurrent source improvement')
            self.assertEqual(git(remote,'show',commit+':reports/research.json'),'completed research')
            self.assertEqual(git(remote,'show',commit+':reports/global/new.json'),'measured')
            self.assertNotIn('reports/global/old.json',git(remote,'ls-tree','-r','--name-only',commit))
            self.assertEqual((a/'.git/global_publish_sha').read_text().strip(),commit)
