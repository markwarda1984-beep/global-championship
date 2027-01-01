"""Exercise the producer schedules against the four-hour decision cutoff."""
import re
import unittest
from pathlib import Path


class InputCadence(unittest.TestCase):
    def test_no_planned_expiry_and_decisions_follow_publication(self):
        workflows = Path(__file__).resolve().parents[1] / '.github/workflows'
        consumer = (workflows / 'execution-intelligence-104.yml').read_text()
        for name in ('discovery', 'scan'):
            text = (workflows / (name + '.yml')).read_text()
            title = text.splitlines()[0].split(': ',1)[1]
            self.assertIn("      - '" + title + "'", consumer)
            cron = re.search(r"cron: '([0-9]+) ([0-9,]+) [*] [*] [*]'", text)
            self.assertIsNotNone(cron)
            hours = sorted(map(int, cron[2].split(',')))
            self.assertTrue({2,8,10,13,16,21}.issubset(hours))
            gaps = [b-a for a,b in zip(hours,hours[1:]+[hours[0]+24])]
            self.assertLessEqual(max(gaps),3)
            self.assertGreater(min(gaps),0)
        self.assertIn("      - 'Championship 4.0 weekly valuation research'", consumer)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", consumer)
