"""Exercise the actual workflow's inline checks, including weekend publications."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
import os


class Recovery(unittest.TestCase):
    def setUp(self):
        self.workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/execution-intelligence-104.yml').read_text()
        self.blocks = [textwrap.dedent(s) for s in re.findall("python3 - <<'PYTHON'\\n(.*?)\\n +PYTHON", self.workflow, re.S)]
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root/'output'
        self.stamp = datetime.now(timezone.utc).isoformat()

    def write(self, name, **fields):
        path = self.root/'reports'/(name+'.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(published_at_utc=self.stamp, orders_enabled=False, **fields)))

    def check(self, block=0):
        self.out.write_text('')
        env = dict(os.environ, GITHUB_OUTPUT=str(self.out), GITHUB_STEP_SUMMARY=str(self.out))
        return subprocess.run([sys.executable, '-c', self.blocks[block]], cwd=self.root,
                              text=True, capture_output=True, env=env)

    def screen(self, seconds, full=True):
        self.stamp = (datetime.now(timezone.utc)-timedelta(seconds=seconds)).isoformat()
        self.write('global/coverage', full_universe_screened=full, screened_count=10,
                   instrument_classification={'screen_by_security_type':{'EQUITY':8}})

    def test_workflow_events_and_failure_guard(self):
        inspect = self.workflow.split('  inspect-screen:')[1].split('  recover-screen:')[0]
        self.assertNotIn("github.event_name == 'schedule'",inspect)
        self.assertIn("github.event_name != 'pull_request'",inspect)
        self.assertIn("github.event.workflow_run.conclusion == 'success'",inspect)
        self.assertIn("needs.recover-screen.result == 'success'", self.workflow)
        self.assertIn("needs.inspect-screen.outputs.refresh == 'false'", self.workflow)

    def test_refresh(self):
        self.assertEqual(self.check().returncode,0)
        self.assertEqual(self.out.read_text().strip(),'refresh=true')
        for age,full,expected in [(3500,True,'false'),(3601,True,'true'),(0,False,'true'),(-100,True,'true')]:
            self.screen(age,full)
            self.assertEqual(self.check().returncode,0)
            self.assertEqual(self.out.read_text().strip(),'refresh='+expected)

    def test_health(self):
        for age,count,ok in [(3700,8,True),(5500,8,False),(100,7,False)]:
            self.screen(age)
            common = dict(screen_utc=self.stamp, inputs_current=True, counts={'FURTHER RESEARCH':8})
            self.write('execution_104/rank_index_120',unique_equities=count, **common)
            self.write('execution_104/decisions_120',stale_dependencies=[], scenarios=2, orders_generated=0, **common)
            result = self.check(1)
            self.assertEqual(result.returncode==0,ok,result.stderr)
