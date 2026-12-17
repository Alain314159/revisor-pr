import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from revisor_pr import providers  # noqa: E402
from revisor_pr.core import (build_package, dedup, parse_json,  # noqa: E402
                             valid_finding)
from revisor_pr.runner import refute, review_one, summary_md  # noqa: E402


def finding(**kw):
    base = {"file": "a.py", "line": 10, "severity": "P1", "title": "t",
            "scenario": "s", "evidence": "e", "fix": "f", "check": "c",
            "confidence": 0.9, "sources": ["gemini"]}
    base.update(kw)
    return base


class CoreTest(unittest.TestCase):
    def test_valid_finding_rejects_invented_file(self):
        self.assertIsNone(valid_finding(finding(file="nope.py"), ["a.py"]))
        self.assertIsNotNone(valid_finding(finding(), ["a.py"]))

    def test_dedup_merges_same_issue(self):
        a = finding(title="shuffle salta filtro",
                    scenario="shuffle reproduce excluidas")
        b = finding(line=15, title="shuffle ignora filtro",
                    scenario="shuffle reproduce excluidas siempre",
                    sources=["glm"])
        out = dedup([a, b])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["sources"], ["gemini", "glm"])

    def test_parse_json_with_fence(self):
        self.assertEqual(parse_json('```json\n{"findings":[]}\n```'),
                         {"findings": []})


class ProvidersTest(unittest.TestCase):
    def test_all_providers_registered(self):
        for name in ("gemini", "glm", "openrouter", "openai", "anthropic",
                     "deepseek", "groq", "generic", "mistral", "cohere",
                     "together", "fireworks", "cerebras", "sambanova",
                     "nvidia", "huggingface", "xai", "perplexity",
                     "ollama", "azure", "bedrock"):
            self.assertIn(name, providers.PROVIDERS)

    def test_missing_key_is_error_not_crash(self):
        for env in list(os.environ):
            if env.endswith("_API_KEY"):
                del os.environ[env]
        text, _, err = providers.call("openai", "hola", timeout=5)
        self.assertIsNone(text)
        self.assertIn("OPENAI_API_KEY", err)


class FlowTest(unittest.TestCase):
    def test_review_and_refute_with_fake_provider(self):
        payload = json.dumps({"findings": [finding()]})
        verdict = json.dumps({"verdicts": [
            {"index": 0, "verdict": "confirmed", "reason": "se sigue"}]})
        calls = []

        def fake(name, prompt, timeout=240):
            calls.append(name)
            return (payload if "Revisa el cambio" in prompt else verdict), 0.1, None

        original = providers.call
        providers.call = fake
        try:
            name, findings, *_ = review_one("gemini", "pkg", ["a.py"], 5)
            self.assertEqual(len(findings), 1)
            refute(findings, "pkg", 5, ["gemini", "glm"])
            self.assertEqual(findings[0]["verdict"], "confirmed")
            self.assertEqual(findings[0]["refuter"], "glm")
        finally:
            providers.call = original

    def test_summary_md(self):
        md = summary_md({"archivos": ["a.py"], "hallazgos": [
            {**finding(), "verdict": "confirmed"}], "bloqueantes": 1,
            "rechazados": 0, "capas": ["ast-grep: no"]})
        self.assertIn("P1", md)


class PackageTest(unittest.TestCase):
    def test_build_package_on_real_repo(self):
        with tempfile.TemporaryDirectory() as d:
            def git(*a):
                subprocess.run(["git", "-C", d, *a], check=True,
                               capture_output=True,
                               env={**os.environ, "GIT_AUTHOR_NAME": "t",
                                    "GIT_AUTHOR_EMAIL": "t@t",
                                    "GIT_COMMITTER_NAME": "t",
                                    "GIT_COMMITTER_EMAIL": "t@t"})
            git("init", "-q", "-b", "main")
            with open(os.path.join(d, "a.py"), "w") as fh:
                fh.write("def suma(a, b):\n    return a + b\n")
            git("add", ".")
            git("commit", "-qm", "base")
            with open(os.path.join(d, "a.py"), "w") as fh:
                fh.write("def suma(a, b):\n    return a - b\n\n"
                         "def usa():\n    return suma(1, 2)\n")
            git("add", ".")
            git("commit", "-qm", "cambio")
            pkg, files = build_package(d, "HEAD~1", "HEAD", 42000)
            self.assertEqual(files, ["a.py"])
            self.assertIn("CHECKLIST DE BORDES", pkg)
            self.assertIn("suma", pkg)


if __name__ == "__main__":
    unittest.main()
