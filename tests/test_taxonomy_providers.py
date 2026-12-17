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
