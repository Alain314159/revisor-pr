import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from revisor_pr import consensus, deterministic

class T(unittest.TestCase):
    def test_redact(self):
        s = deterministic.redact('api_key = "abcdef123456" y ghp_1234567890abcd')
        self.assertNotIn("abcdef123456", s); self.assertIn("REDACTADO", s)
    def test_consensus(self):
        f = [{"confidence": .6, "sources": ["a"]}]
        consensus.consensus(f, {0: [("b", "confirmed"), ("c", "confirmed")]})
        self.assertEqual(f[0]["verdict"], "confirmed")
        self.assertGreater(f[0]["confidence"], .6)
    def test_precision(self):
        f = [{"severity": "P1", "scenario": "", "evidence": ""}]
        consensus.precision_filter(f); self.assertEqual(f[0]["severity"], "P3")
    def test_effort(self):
        names, _ = consensus.effort(["a", "b"], ["x.py"], 100)
        self.assertEqual(names, ["a"])
        names, _ = consensus.effort(["a", "b"], ["auth/login.py"], 100)
        self.assertEqual(len(names), 2)
    def test_learnings(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".revisor-pr"))
            open(os.path.join(d, ".revisor-pr", "learnings.md"), "w").write("ojo shuffle")
            self.assertIn("shuffle", consensus.learnings(d))
    def test_sarif(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "codeql.sarif"), "w").write(
                '{"runs":[{"results":[{"ruleId":"x","message":{"text":"m"},'
                '"locations":[{"physicalLocation":{"artifactLocation":'
                '{"uri":"a.py"},"region":{"startLine":3}}}]}]}]}')
            notes, f = deterministic.codeql_sarif(d)
            self.assertEqual(f[0]["line"], 3)
if __name__ == "__main__":
    unittest.main()
