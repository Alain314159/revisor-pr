import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from revisor_pr import layers, lsp  # noqa: E402

FAKE = os.path.join(os.path.dirname(__file__), "fake_lsp.py")


def make_repo(d, ext=".vue"):
    with open(os.path.join(d, f"Comp{ext}"), "w") as fh:
        fh.write("export function suma(a, b) { return helper(a) + b }\n")
    with open(os.path.join(d, f"caller{ext}"), "w") as fh:
        fh.write("<template/>\n<script>\nimport { suma } from './Comp'\n"
                 "const x = suma(1, 2)\n</script>\n")
    return [f"Comp{ext}"]


def spec(name, exts, options=None):
    return lsp.ServerSpec(name, name, [sys.executable, FAKE], exts,
                          options or {})


class LspGraphTest(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        os.environ.pop("FAKE_LSP_MODE", None)
        os.environ.pop("FAKE_LSP_LOG", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def test_volar_call_hierarchy_exact_edges_and_init_options(self):
        with tempfile.TemporaryDirectory() as d:
            files = make_repo(d)
            tsdk = os.path.join(d, "node_modules", "typescript", "lib")
            os.makedirs(tsdk)
            open(os.path.join(tsdk, "typescript.js"), "w").close()
            log = os.path.join(d, "fake.log")
            os.environ["FAKE_LSP_LOG"] = log
            servers = lsp.discover_servers(d)  # sin binario: puede ser []
            self.assertEqual(lsp.find_tsdk(d), tsdk)
            graph, notes = lsp.collect_graph(
                d, ["suma"], files, total_timeout=20,
                servers=[spec("volar", lsp.VUE_EXTS,
                              {"vue": {"hybridMode": False},
                               "typescript": {"tsdk": tsdk}})])
            edges = graph.sorted_edges()
            exact = [e for e in edges if e.confidence >= 0.9]
            self.assertTrue(any(e.kind == "incoming-call"
                                and e.confidence == 0.98
                                and "lsp:volar" in e.sources
                                for e in exact), edges)
            self.assertTrue(any(e.kind == "outgoing-call" for e in exact))
            # La heuristica caller.vue:4 no duplica: queda debajo.
            self.assertTrue(any(e.confidence == 0.45 for e in edges))
            self.assertIn("confianza 0.98", graph.render())
            with open(log) as fh:
                entries = [json.loads(x) for x in fh]
            init = [e for e in entries if e.get("method") == "initialize"]
            self.assertEqual(
                init[0]["initializationOptions"]["vue"]["hybridMode"], False)
            self.assertEqual(
                init[0]["initializationOptions"]["typescript"]["tsdk"], tsdk)
            # El cliente respondio a workspace/configuration del servidor.
            replies = [e["config_reply"] for e in entries
                       if "config_reply" in e]
            self.assertEqual(replies[0]["result"], [None])
            self.assertTrue(any("aristas exactas" in n for n in notes))

    def test_kotlin_without_call_hierarchy_falls_back_to_references(self):
        os.environ["FAKE_LSP_MODE"] = "no-call-hierarchy"
        with tempfile.TemporaryDirectory() as d:
            files = make_repo(d, ".kt")
            graph, _ = lsp.collect_graph(
                d, ["suma"], files, total_timeout=20,
                servers=[spec("kotlin", lsp.KOTLIN_EXTS)])
            refs = [e for e in graph.sorted_edges() if e.kind == "reference"]
            self.assertEqual(len(refs), 1)
            self.assertEqual(refs[0].confidence, 0.90)
            self.assertIn("lsp:kotlin", refs[0].sources)

    def test_slow_server_times_out_and_degrades_to_heuristic(self):
        os.environ["FAKE_LSP_MODE"] = "slow"
        with tempfile.TemporaryDirectory() as d:
            files = make_repo(d)
            start = time.monotonic()
            graph, notes = lsp.collect_graph(
                d, ["suma"], files, total_timeout=3, per_request=0.3,
                servers=[spec("volar", lsp.VUE_EXTS)])
            self.assertLess(time.monotonic() - start, 6)
            self.assertTrue(any("degradado" in n for n in notes), notes)
            self.assertTrue(any(e.confidence == 0.45
                                for e in graph.sorted_edges()))

    def test_crashing_server_degrades_not_raises(self):
        os.environ["FAKE_LSP_MODE"] = "crash"
        with tempfile.TemporaryDirectory() as d:
            files = make_repo(d, ".kt")
            graph, notes = lsp.collect_graph(
                d, ["suma"], files, total_timeout=10,
                servers=[spec("kotlin", lsp.KOTLIN_EXTS)])
            self.assertTrue(any("degradado" in n for n in notes), notes)
            self.assertTrue(graph.sorted_edges())  # heuristica

    def test_missing_binary_and_disabled_lsp_still_graph(self):
        with tempfile.TemporaryDirectory() as d:
            files = make_repo(d)
            bad = lsp.ServerSpec("volar", "Volar", ["/no/existe/volar"],
                                 lsp.VUE_EXTS)
            graph, notes = lsp.collect_graph(
                d, ["suma"], files, total_timeout=5, servers=[bad])
            self.assertTrue(any("degradado" in n for n in notes))
            graph, notes = lsp.collect_graph(
                d, ["suma"], files, total_timeout=0)
            self.assertTrue(any("desactivado" in n for n in notes))
            self.assertTrue(all(e.confidence == 0.45
                                for e in graph.sorted_edges()))

    def test_graph_merge_upgrades_heuristic_to_exact(self):
        g = lsp.Graph()
        src = g.site_node("caller.vue", "caller.vue", 5)
        dst = g.symbol_node("suma")
        g.add_edge(src, dst, "heuristic-reference", 0.45,
                   "heuristic:regex", "caller.vue", 5)
        g.add_edge(src, dst, "reference", 0.90, "lsp:volar",
                   "caller.vue", 5)
        edges = g.sorted_edges()
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0].confidence, 0.90)
        self.assertEqual(set(edges[0].sources),
                         {"heuristic:regex", "lsp:volar"})
        self.assertEqual(g.to_dict()["edges"][0]["confidence"], 0.90)

    def test_layers_collect_integrates_fake_volar_via_env(self):
        with tempfile.TemporaryDirectory() as d:
            files = make_repo(d)
            os.environ["REVISOR_LSP_VUE_CMD"] = f"{sys.executable} {FAKE}"
            os.environ["REVISOR_LSP_TIMEOUT"] = "20"
            notes, extra = layers.collect(d, ["suma"], files)
            self.assertTrue(any("Volar" in n and "exactas" in n
                                for n in notes), notes)
            self.assertIn("Grafo de llamadas", extra)
            self.assertIn("confianza 0.98", extra)


if __name__ == "__main__":
    unittest.main()
