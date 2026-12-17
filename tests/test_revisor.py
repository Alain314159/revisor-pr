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


class SandboxTest(unittest.TestCase):
    def _repo(self, files):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, True))
        for path, text in files.items():
            full = os.path.join(d, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as fh:
                fh.write(text)
        return d

    def test_detect_python_only_affected(self):
        from revisor_pr.sandbox import detect_plans
        d = self._repo({
            "src/suma.py": "def suma(a, b):\n    return a + b\n",
            "src/otro.py": "X = 1\n",
            "tests/test_suma.py": "from suma import suma\n",
            "tests/test_otro.py": "from otro import X\n"})
        plans, _ = detect_plans(d, ["src/suma.py"])
        self.assertEqual(len(plans), 1)
        self.assertEqual(plans[0]["name"], "unittest")
        self.assertEqual(plans[0]["test_files"], ["tests/test_suma.py"])
        self.assertNotIn("test_otro", " ".join(plans[0]["argv"]))

    def test_detect_node_jest_and_opaque_script_skipped(self):
        from revisor_pr.sandbox import detect_plans
        d = self._repo({
            "package.json": json.dumps(
                {"scripts": {"test": "jest"},
                 "devDependencies": {"jest": "^29"}}),
            "src/util.js": "module.exports = 1;\n",
            "src/util.test.js": "test('x', () => {});\n",
            "src/lejos.test.js": "test('y', () => {});\n"})
        plans, _ = detect_plans(d, ["src/util.js"])
        self.assertEqual(plans[0]["name"], "jest")
        self.assertIn("src/util.test.js", plans[0]["argv"])
        self.assertNotIn("src/lejos.test.js", plans[0]["argv"])
        d2 = self._repo({
            "package.json": json.dumps({"scripts": {"test": "./run.sh"}}),
            "src/util.js": "x", "src/util.test.js": "y"})
        plans2, notes2 = detect_plans(d2, ["src/util.js"])
        self.assertEqual(plans2, [])
        self.assertTrue(any("no filtrable" in n for n in notes2))

    def test_run_pass_fail_env_scrubbed_and_attach(self):
        from revisor_pr.sandbox import attach_evidence, run_affected
        os.environ["FAKE_API_KEY"] = "secreto-no-pasa"
        self.addCleanup(os.environ.pop, "FAKE_API_KEY", None)
        d = self._repo({
            "src/suma.py": "def suma(a, b):\n    return a - b\n",
            "tests/test_suma.py":
                "import os, unittest\nfrom suma import suma\n"
                "class T(unittest.TestCase):\n"
                "    def test_suma(self):\n"
                "        self.assertNotIn('FAKE_API_KEY', os.environ)\n"
                "        self.assertEqual(suma(2, 1), 3)\n"})
        ev = run_affected(d, ["src/suma.py"], timeout=60)
        self.assertEqual(ev["resumen"]["failed"], 1, ev)
        self.assertNotIn("secreto-no-pasa", json.dumps(ev))
        f = finding(file="src/suma.py", confidence=0.6)
        attach_evidence([f], ev)
        self.assertEqual(f["exec"], "failed")
        self.assertAlmostEqual(f["confidence"], 0.8)
        self.assertIn("test_suma", json.dumps(f["exec_evidence"]))

    def test_passing_does_not_reject_and_infra_inconclusive(self):
        from revisor_pr.sandbox import attach_evidence, run_affected
        d = self._repo({
            "src/ok.py": "def ok():\n    return 1\n",
            "tests/test_ok.py":
                "import unittest\nfrom ok import ok\n"
                "class T(unittest.TestCase):\n"
                "    def test_ok(self):\n"
                "        self.assertEqual(ok(), 1)\n",
            "src/roto.py": "X = 1\n",
            "tests/test_roto.py": "import modulo_que_no_existe_xyz\n"})
        ev = run_affected(d, ["src/ok.py"], timeout=60)
        self.assertEqual(ev["resumen"]["passed"], 1, ev)
        f = finding(file="src/ok.py", confidence=0.9)
        attach_evidence([f], ev)
        self.assertEqual(f["exec"], "passed")
        self.assertAlmostEqual(f["confidence"], 0.85)
        self.assertNotIn("exec_filter", f)
        ev2 = run_affected(d, ["src/roto.py"], timeout=60)
        self.assertEqual(ev2["resumen"]["inconclusive"], 1, ev2)
        g = finding(file="src/roto.py", confidence=0.6)
        attach_evidence([g], ev2)
        self.assertEqual(g["exec"], "inconclusive")
        self.assertAlmostEqual(g["confidence"], 0.6)

    def test_timeout_is_inconclusive(self):
        from revisor_pr.sandbox import run_affected
        d = self._repo({
            "src/lento.py": "X = 1\n",
            "tests/test_lento.py":
                "import time, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_lento(self):\n"
                "        time.sleep(30)\n"})
        ev = run_affected(d, ["src/lento.py"], timeout=10)
        # timeout global minimo 10s: el plan se corta y es inconcluso
        self.assertEqual(ev["resumen"]["inconclusive"], 1, ev)
        self.assertTrue(ev["planes"][0]["timeout"])


class RunnerSandboxTest(unittest.TestCase):
    def test_main_runs_affected_tests_as_evidence(self):
        from revisor_pr import runner
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, True))

        def git(*a):
            subprocess.run(["git", "-C", d, *a], check=True,
                           capture_output=True,
                           env={**os.environ, "GIT_AUTHOR_NAME": "t",
                                "GIT_AUTHOR_EMAIL": "t@t",
                                "GIT_COMMITTER_NAME": "t",
                                "GIT_COMMITTER_EMAIL": "t@t"})

        def write(path, text):
            full = os.path.join(d, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as fh:
                fh.write(text)

        git("init", "-q", "-b", "main")
        write("src/suma.py", "def suma(a, b):\n    return a + b\n")
        write("tests/test_suma.py",
              "import unittest\nfrom suma import suma\n"
              "class T(unittest.TestCase):\n"
              "    def test_suma(self):\n"
              "        self.assertEqual(suma(2, 1), 3)\n")
        git("add", ".")
        git("commit", "-qm", "base")
        write("src/suma.py", "def suma(a, b):\n    return a - b\n")
        git("add", ".")
        git("commit", "-qm", "rompe suma")
        prompts = []

        def fake(name, prompt, timeout=240):
            prompts.append(prompt)
            return json.dumps({"findings": [finding(
                file="src/suma.py", confidence=0.6)]}), 0.1, None

        original = providers.call
        providers.call = fake
        env = {"INPUT_REPO": d, "INPUT_BASE": "HEAD~1",
               "INPUT_HEAD": "HEAD", "INPUT_REVIEWERS": "gemini",
               "INPUT_FAIL_ON": "", "INPUT_RUN_TESTS": "true",
               "INPUT_OUTPUT": os.path.join(d, "out.json")}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            self.assertEqual(runner.main(), 0)
        finally:
            providers.call = original
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.assertIn("Evidencia ejecutable", prompts[0])
        self.assertIn("failed", prompts[0])
        with open(os.path.join(d, "out.json")) as fh:
            result = json.load(fh)
        self.assertEqual(result["tests"]["resumen"]["failed"], 1)
        self.assertEqual(result["hallazgos"][0]["exec"], "failed")
        self.assertAlmostEqual(result["hallazgos"][0]["confidence"], 0.8)
