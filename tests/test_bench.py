import copy
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from revisor_pr import bench, providers, runner  # noqa: E402


def finding(**kw):
    base = {"file": "src/stats.py", "line": 6, "severity": "P1",
            "title": "division por cero con lista vacia",
            "scenario": "average([]) divide por len 0",
            "evidence": "/ len(items)", "fix": "guarda", "check": "test",
            "confidence": 0.9, "sources": ["gemini"]}
    base.update(kw)
    return base


class DatasetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = bench.load_cases()

    def test_dataset_shape(self):
        self.assertGreaterEqual(len(self.cases), 15)
        bugs = sum(len(c["expected"]) for c in self.cases)
        clean = sum(1 for c in self.cases if not c["expected"])
        self.assertGreaterEqual(bugs, 12)
        self.assertGreaterEqual(clean, 4)  # sin limpios no hay precision
        cats = {c["category"] for c in self.cases}
        self.assertGreaterEqual(len(cats), 8)

    def test_validation_rejects_broken_truth(self):
        bad = copy.deepcopy(self.cases[:1])
        bad[0]["expected"][0]["line"] = 9999
        with self.assertRaises(ValueError):
            bench.validate_cases(bad)
        bad = copy.deepcopy(self.cases[:2])
        bad[1]["id"] = bad[0]["id"]
        with self.assertRaises(ValueError):
            bench.validate_cases(bad)

    def test_materialize_and_package(self):
        from revisor_pr.core import build_package
        case = self.cases[0]
        with tempfile.TemporaryDirectory() as root:
            repo = bench.materialize(case, root)
            pkg, files = build_package(repo, "HEAD~1", "HEAD", 42000)
        self.assertEqual(files, ["src/stats.py"])
        self.assertIn("CHECKLIST DE BORDES", pkg)
        self.assertIn("average", pkg)


class ScoringTest(unittest.TestCase):
    def setUp(self):
        self.expected = [{"file": "src/stats.py", "line": 6,
                          "severity": "P1", "tolerance": 4,
                          "keywords": ["!cero", "vacia", "empty"]}]

    def test_match_needs_file_line_and_keywords(self):
        self.assertGreater(bench.match_score(finding(),
                                             self.expected[0]), 0)
        self.assertEqual(bench.match_score(
            finding(file="otro.py"), self.expected[0]), 0)
        self.assertEqual(bench.match_score(
            finding(line=40), self.expected[0]), 0)
        # Una keyword normal sola no fabrica un TP.
        weak = finding(title="lista vacia", scenario="sin mas",
                       evidence="")
        self.assertEqual(bench.match_score(weak, self.expected[0]), 0)

    def test_score_counts_tp_fp_fn_without_double_count(self):
        dup = finding(line=7)
        bogus = finding(line=6, title="estilo feo",
                        scenario="nombre corto", evidence="")
        score = bench.score_case([finding(), dup, bogus],
                                 self.expected)
        self.assertEqual((score["tp"], score["fp"], score["fn"]),
                         (1, 2, 0))

    def test_clean_case_every_finding_is_fp(self):
        score = bench.score_case([finding()], [])
        self.assertEqual((score["tp"], score["fp"], score["fn"]),
                         (0, 1, 0))

    def test_metrics_and_wilson(self):
        m = bench.metrics(tp=8, fp=2, fn=2)
        self.assertAlmostEqual(m["precision"], 0.8)
        self.assertAlmostEqual(m["recall"], 0.8)
        lo, hi = m["recall_ci95"]
        self.assertLess(lo, 0.8)
        self.assertGreater(hi, 0.8)
        self.assertIsNone(bench.metrics(0, 0, 3)["precision"])


class AutoDetectTest(unittest.TestCase):
    def test_one_key_is_enough(self):
        self.assertEqual(providers.detect({"GLM_API_KEY": "x"}),
                         ["glm"])
        self.assertEqual(providers.detect({"ZAI_API_KEY": "x"}),
                         ["glm"])

    def test_auto_caps_at_two_and_prefers_free(self):
        env = {"OPENAI_API_KEY": "x", "GEMINI_API_KEY": "x",
               "GROQ_API_KEY": "x"}
        self.assertEqual(providers.detect(env), ["gemini", "groq"])

    def test_no_keys_and_ollama_needs_explicit_url(self):
        self.assertEqual(providers.detect({}), [])
        self.assertEqual(providers.detect(
            {"OLLAMA_BASE_URL": "http://localhost:11434/v1"}),
            ["ollama"])

    def test_runner_without_keys_fails_clean(self):
        with mock.patch.dict(os.environ, {"INPUT_REVIEWERS": "auto"},
                             clear=True):
            self.assertEqual(runner.main(), 1)


class EndToEndFakeTest(unittest.TestCase):
    def test_paired_solo_and_combo_with_fake_providers(self):
        cases = [c for c in bench.load_cases()
                 if c["id"] in ("zero-division", "clean-zero-guard")]
        calls = []

        def fake(name, prompt, timeout=240):
            calls.append((name, "refute" if "verificador" in prompt
                          else "review"))
            if "verificador" in prompt:
                return json.dumps({"verdicts": [
                    {"index": i, "verdict": "confirmed",
                     "reason": "se sigue"} for i in range(8)]}), 0.1, None
            # gemini caza el fallo plantado; glm no ve nada. En el
            # caso limpio la guarda "if not items" esta en el paquete.
            if name == "gemini" and "if not items" not in prompt:
                return json.dumps({"findings": [finding()]}), 0.1, None
            return json.dumps({"findings": []}), 0.1, None

        report = bench.run_bench(
            cases, bench.configs_for(["gemini", "glm"]),
            call_fn=fake, log=lambda *a: None)
        cfg = report["configuraciones"]
        self.assertEqual(cfg["solo:gemini"]["resumen"]["recall"], 1.0)
        self.assertEqual(cfg["solo:gemini"]["resumen"]["precision"],
                         1.0)
        self.assertEqual(cfg["solo:glm"]["resumen"]["recall"], 0.0)
        self.assertEqual(cfg["combo:gemini+glm"]["resumen"]["recall"],
                         1.0)
        # Pareado: cada proveedor revisa cada caso una sola vez.
        reviews = [c for c in calls if c[1] == "review"]
        self.assertEqual(len(reviews), 2 * len(cases))
        md = bench.render_markdown(report)
        self.assertIn("solo:gemini", md)
        self.assertIn("Wilson", md)

    def test_provider_error_excluded_but_counted(self):
        cases = [c for c in bench.load_cases()
                 if c["id"] == "zero-division"]

        def fake(name, prompt, timeout=240):
            return None, 0.1, "sin GEMINI_API_KEY"

        report = bench.run_bench(cases, {"solo:gemini": ["gemini"]},
                                 call_fn=fake, log=lambda *a: None)
        resumen = report["configuraciones"]["solo:gemini"]["resumen"]
        self.assertEqual(resumen["errores"], 1)
        self.assertIsNone(resumen["recall"])  # no un 0% enganoso

    def test_dry_run_needs_no_keys(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(bench.main(["--dry-run"]), 0)


if __name__ == "__main__":
    unittest.main()
