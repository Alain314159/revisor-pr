import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from revisor_pr import providers, taxonomy

class TaxonomyTest(unittest.TestCase):
    def test_route_android_vue(self):
        ids = [n["id"] for n in taxonomy.route(["a.kt", "b.vue"])]
        for x in ("determinista", "acceso-inyeccion", "logica-bordes",
                  "concurrencia", "android", "vue", "libre"):
            self.assertIn(x, ids)
    def test_route_python_no_android(self):
        ids = [n["id"] for n in taxonomy.route(["a.py"])]
        self.assertNotIn("android", ids); self.assertNotIn("vue", ids)
    def test_prompt_class(self):
        self.assertIn("Clase asignada", taxonomy.prompt_for(0, ["a.kt"]))

class FakeHttpTest(unittest.TestCase):
    def test_all_providers_contract(self):
        # Contrato fake: sin clave, error limpio sin excepcion ni red.
        for name in providers.PROVIDERS:
            env = {k: v for k, v in os.environ.items()
                   if "KEY" not in k and "TOKEN" not in k}
            old = dict(os.environ); os.environ.clear(); os.environ.update(env)
            try:
                text, secs, err = providers.call(name, "hola", timeout=1)
            finally:
                os.environ.clear(); os.environ.update(old)
            self.assertIsNone(text, name); self.assertTrue(err, name)

if __name__ == "__main__":
    unittest.main()

class SoloPassesTest(unittest.TestCase):
    def test_solo_sequential_per_class_smaller_package(self):
        from revisor_pr.core import targeted_package
        from revisor_pr.runner import review_solo
        import json as _json
        calls = []
        def fake(name, prompt, timeout=240):
            calls.append(prompt)
            return _json.dumps({"findings": []}), 0.1, None
        pkg = "## Diff\n" + "x" * 30000 + "\n## Unidades envolventes\n" + "y" * 30000
        findings, meta = review_solo("gemini", pkg, ["a.kt"], 5, fake)
        ids = [n["id"] for n in taxonomy.passes(["a.kt"])]
        self.assertEqual(len(calls), len(ids))  # una pasada por clase
        for prompt, cid in zip(calls, ids):
            self.assertIn(f"Clase asignada ({cid})", prompt)
            self.assertLess(len(prompt), 34000)  # paquete apuntado menor
        self.assertEqual(findings, [])
        self.assertLessEqual(len(targeted_package(pkg)), 26000)
    def test_solo_stops_on_429(self):
        from revisor_pr.runner import review_solo
        calls = []
        def fake(name, prompt, timeout=240):
            calls.append(1)
            return None, 0.1, "429 cuota"
        _, meta = review_solo("gemini", "pkg", ["a.kt"], 5, fake)
        self.assertEqual(len(calls), 1)
        self.assertIn("detenido", meta)

class P0Test(unittest.TestCase):
    def test_nit_cost_chunks_gate(self):
        from revisor_pr import consensus
        f=[{"severity":"P3","title":"estilo nombre","scenario":"x","confidence":0.9},
           {"severity":"P1","title":"rompe","scenario":"x","confidence":0.9,
            "evidence":"e","check":"test"}]
        kept,dropped=consensus.nit_filter(f)
        self.assertEqual((len(kept),dropped),(1,1))
        self.assertEqual(consensus.cost_plan("expres",["a","b"],[],0)[0],["a"])
        self.assertEqual(len(consensus.chunks(list(range(20)))),3)
        g=[{"severity":"P1","title":"x","scenario":"s"}]
        consensus.executable_gate(g)
        self.assertEqual(g[0]["severity"],"P3")
