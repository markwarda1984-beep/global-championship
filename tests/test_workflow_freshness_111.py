import unittest
from pathlib import Path


class WorkflowFreshnessTest(unittest.TestCase):
    def test_decisions_follow_all_published_research_inputs(self):
        text = (Path(__file__).parents[1] / '.github/workflows/execution-intelligence-104.yml').read_text()
        for workflow in (
            'Championship measured global expansion',
            'Championship 5.2 underfollowed discovery radar',
            'Championship background evidence research',
        ):
            self.assertIn(f"- '{workflow}'", text)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", text)


if __name__ == '__main__':
    unittest.main()
