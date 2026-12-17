import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from revisor_pr import github_pr  # noqa: E402
from revisor_pr.core import (cap_findings, parse_commentable,  # noqa: E402
                             validate_suggestion)
from revisor_pr.github_pr import (GitHubClient, fingerprint,  # noqa: E402
                                  format_inline, learnings_prompt,
                                  publish, summarize_threads)


def finding(**kw):
    base = {"file": "a.py", "line": 2, "end_line": 2, "severity": "P1",
            "title": "resta en vez de sumar", "scenario": "suma(1,2) da -1",
            "evidence": "return a - b", "fix": "sumar", "check": "test",
            "suggestion": "", "confidence": 0.9, "sources": ["gemini"],
            "verdict": "confirmed"}
    base.update(kw)
    return base


class FakeTransport:
    """Mock de la GitHub API: registra llamadas, responde por ruta."""

    def __init__(self, review_comments=(), issue_comments=(),
                 graphql=None):
        self.calls = []
        self.review_comments = list(review_comments)
        self.issue_comments = list(issue_comments)
        self.graphql = graphql

    def __call__(self, method, url, headers, payload):
        self.calls.append((method, url, payload))
        if url.endswith("/graphql"):
            return 200, self.graphql
        if method == "GET" and "/pulls/7/comments" in url:
            return 200, self.review_comments
        if method == "GET" and "/issues/7/comments" in url:
            return 200, self.issue_comments
        return 201, {"id": 99}

    def methods_paths(self):
        return [(m, u.split("api.github.com")[-1])
                for m, u, _ in self.calls]


def client(transport):
    return GitHubClient("token-de-prueba", "owner/repo",
                        transport=transport)


class PublishTest(unittest.TestCase):
    def test_una_sola_review_y_resumen_sticky_creado(self):
        t = FakeTransport()
        counts = publish(client(t), 7, "abc123",
                         [finding(), finding(line=3, end_line=3,
                                             title="otro fallo distinto")],
                         {"a.py": {1, 2, 3, 4}},
                         lambda c: f"resumen {c['inline_publicados']}")
        self.assertEqual(counts["inline_publicados"], 2)
        self.assertEqual(counts["resumen"], "created")
        reviews = [c for c in t.calls if c[0] == "POST"
                   and c[1].endswith("/pulls/7/reviews")]
        self.assertEqual(len(reviews), 1)  # unica review, no una por hilo
        payload = reviews[0][2]
        self.assertEqual(payload["event"], "COMMENT")
        self.assertEqual(payload["commit_id"], "abc123")
        self.assertEqual(len(payload["comments"]), 2)
        self.assertIn("revisor-pr:fp=", payload["comments"][0]["body"])

    def test_dedup_contra_corrida_anterior_y_sticky_se_edita(self):
        f = finding()
        t = FakeTransport(
            review_comments=[{"body": format_inline(f)}],
            issue_comments=[{"id": 42,
                             "body": github_pr.SUMMARY_MARKER + "\nviejo"}])
        counts = publish(client(t), 7, "abc", [f], {"a.py": {2}},
                         lambda c: "resumen nuevo")
        self.assertEqual(counts["inline_publicados"], 0)
        self.assertEqual(counts["duplicados_omitidos"], 1)
        self.assertEqual(counts["resumen"], "updated")
        # Sin review vacia; el resumen se edita con PATCH, no se apila.
        self.assertFalse(any(u.endswith("/reviews")
                             for _, u, _ in t.calls))
        patches = [c for c in t.calls if c[0] == "PATCH"]
        self.assertEqual(len(patches), 1)
        self.assertTrue(patches[0][1].endswith("/issues/comments/42"))
        self.assertIn("resumen nuevo", patches[0][2]["body"])

    def test_fuera_del_diff_solo_resumen_no_tumba_review(self):
        t = FakeTransport()
        counts = publish(client(t), 7, "abc",
                         [finding(line=50, end_line=50)],
                         {"a.py": {1, 2}}, lambda c: "resumen")
        self.assertEqual(counts["solo_resumen"], 1)
        self.assertEqual(counts["inline_publicados"], 0)
        self.assertFalse(any(u.endswith("/reviews")
                             for _, u, _ in t.calls))

    def test_multilinea_usa_start_line(self):
        t = FakeTransport()
        publish(client(t), 7, "abc", [finding(line=2, end_line=4)],
                {"a.py": {2, 3, 4}}, lambda c: "r")
        comment = [c for c in t.calls if c[1].endswith("/reviews")][0][2]
        comment = comment["comments"][0]
        self.assertEqual((comment["start_line"], comment["line"]), (2, 4))

    def test_huella_estable_sin_linea(self):
        self.assertEqual(fingerprint(finding(line=2)),
                         fingerprint(finding(line=99, severity="P3")))


class SuggestionTest(unittest.TestCase):
    TEXT = "def suma(a, b):\n    return a - b\n"

    def test_aplica_limpio_y_se_publica(self):
        f = finding(suggestion="    return a + b")
        ok, _ = validate_suggestion(f, self.TEXT, {1, 2})
        self.assertTrue(ok)
        f["suggestion_valid"] = True
        self.assertIn("```suggestion\n    return a + b\n```",
                      format_inline(f))

    def test_rechazadas_no_se_publican(self):
        cases = [
            finding(suggestion="    return a - b"),        # identica
            finding(suggestion="```\n    return a + b"),    # vallas
            finding(suggestion="    return a +"),          # sintaxis
            finding(line=9, end_line=9, suggestion="x = 1"),  # fuera
        ]
        for f in cases:
            ok, reason = validate_suggestion(f, self.TEXT, {1, 2})
            self.assertFalse(ok, (f, reason))
            f["suggestion_valid"] = False
            self.assertNotIn("```suggestion", format_inline(f))

    def test_rango_fuera_del_diff(self):
        f = finding(line=1, end_line=2,
                    suggestion="def suma(a, b):\n    return a + b")
        ok, reason = validate_suggestion(f, self.TEXT, {2})
        self.assertFalse(ok)
        self.assertIn("diff", reason)


class AntiRuidoTest(unittest.TestCase):
    def test_tope_duro_10_aunque_pidan_mas(self):
        many = [finding(title=f"fallo {i}", severity="P3",
                        confidence=i / 100) for i in range(15)]
        many.append(finding(title="grave", severity="P1"))
        kept, omitted = cap_findings(many, max_findings=50)
        self.assertEqual(len(kept), 10)
        self.assertEqual(omitted, 6)
        self.assertEqual(kept[0]["severity"], "P1")

    def test_commentable_solo_lineas_del_diff(self):
        diff = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n"
                "@@ -1,3 +1,3 @@\n ctx\n-vieja\n+nueva\n ctx2\n"
                "diff --git a/b.py b/b.py\n--- a/b.py\n+++ b/b.py\n"
                "@@ -10,1 +10,2 @@\n ctx\n+extra\n")
        self.assertEqual(parse_commentable(diff),
                         {"a.py": {1, 2, 3}, "b.py": {10, 11}})


class LearningsTest(unittest.TestCase):
    def thread(self, title, resolved, reactions):
        body = format_inline(finding(title=title))
        return {"isResolved": resolved, "comments": {"nodes": [
            {"body": body, "reactions": {"nodes": [
                {"content": r} for r in reactions]}}]}}

    def test_reacciones_y_resueltos(self):
        threads = [self.thread("falso positivo claro", False,
                               ["THUMBS_DOWN"]),
                   self.thread("bug real arreglado", True, ["THUMBS_UP"]),
                   {"isResolved": True, "comments": {"nodes": [
                       {"body": "comentario humano",
                        "reactions": {"nodes": []}}]}}]
        out = summarize_threads(threads)
        self.assertEqual(out["hilos_propios"], 2)
        self.assertEqual(out["resueltos"], 1)
        self.assertEqual(out["titulos_rechazados"],
                         ["falso positivo claro"])
        self.assertEqual(out["titulos_aceptados"], ["bug real arreglado"])
        prompt = learnings_prompt(out)
        self.assertIn("falso positivo", prompt)

    def test_fetch_learnings_graphql_mock(self):
        graphql = {"data": {"repository": {"pullRequest": {
            "reviewThreads": {"nodes": [
                self.thread("bug real", True, ["HEART"])]}}}}}
        t = FakeTransport(graphql=graphql)
        out = client(t).fetch_learnings(7)
        self.assertEqual(out["resueltos"], 1)
        self.assertEqual(out["positivos"], 1)
        self.assertEqual(t.calls[0][2]["variables"]["pr"], 7)


if __name__ == "__main__":
    unittest.main()


class RunnerIntegrationTest(unittest.TestCase):
    def test_main_publica_inline_y_sticky_con_mocks(self):
        import json as _json
        import subprocess
        import tempfile
        from revisor_pr import providers, runner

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
            git("add", "."); git("commit", "-qm", "base")
            with open(os.path.join(d, "a.py"), "w") as fh:
                fh.write("def suma(a, b):\n    return a - b\n")
            git("add", "."); git("commit", "-qm", "cambio")
            out = os.path.join(d, "out.json")
            payload = _json.dumps({"findings": [finding(
                suggestion="    return a + b")]})
            transport = FakeTransport(graphql={"data": {"repository": {
                "pullRequest": {"reviewThreads": {"nodes": []}}}}})
            saved_env = dict(os.environ)
            saved_call = providers.call
            saved_client = github_pr.GitHubClient
            os.environ.update({
                "INPUT_REPO": d, "INPUT_BASE": "HEAD~1",
                "INPUT_HEAD": "HEAD", "INPUT_REVIEWERS": "gemini",
                "INPUT_FAIL_ON": "", "INPUT_OUTPUT": out,
                "INPUT_GITHUB_TOKEN": "token-de-prueba",
                "GITHUB_REPOSITORY": "owner/repo",
                "INPUT_PR_NUMBER": "7"})
            providers.call = lambda n, p, t=240: (payload, 0.1, None)
            github_pr.GitHubClient = lambda *a, **k: GitHubClient(
                "token-de-prueba", "owner/repo", transport=transport)
            try:
                self.assertEqual(runner.main(), 0)
            finally:
                providers.call = saved_call
                github_pr.GitHubClient = saved_client
                os.environ.clear(); os.environ.update(saved_env)
            result = _json.load(open(out))
            self.assertTrue(result["github"]["publicado"])
            self.assertEqual(result["github"]["inline_publicados"], 1)
            self.assertEqual(result["github"]["resumen"], "created")
            review = [c for c in transport.calls
                       if c[1].endswith("/reviews")][0][2]
            self.assertIn("```suggestion", review["comments"][0]["body"])
