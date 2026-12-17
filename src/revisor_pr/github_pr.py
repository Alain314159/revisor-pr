"""Publicacion en el PR via GitHub API (solo stdlib).

UX anti-ruido:
- UNA sola review por corrida con todos los comentarios inline
  (evento COMMENT, nunca REQUEST_CHANGES: bloquear es de fail-on).
- Dedup entre corridas por huella oculta en cada comentario: si el
  hallazgo ya se publico (aunque este resuelto), no se repite.
- Resumen sticky: un unico comentario de resumen que se EDITA
  (PATCH) en cada corrida en vez de apilar uno nuevo.
- Maximo 10 hallazgos publicados; el resto solo cuenta en el resumen.
- Sugerencias aplicables (```suggestion) solo si el runner las
  valido contra el diff y el archivo en head.
- Aprendizajes: reacciones y hilos resueltos de comentarios propios
  anteriores se resumen y se inyectan en la siguiente revision.
"""
import hashlib
import json
import re
import urllib.error
import urllib.request

from .core import norm_tokens

SUMMARY_MARKER = "<!-- revisor-pr:summary -->"
MAX_FINDINGS = 10
_FP_RE = re.compile(r"<!--\s*revisor-pr:fp=([0-9a-f]{16})\s*-->")
_TITLE_RE = re.compile(r"\*\*P[123]\*\*\s*(.+)")


class GitHubError(Exception):
    pass


def fingerprint(finding):
    """Huella estable entre corridas: archivo + titulo normalizado.

    Sin linea (se mueve con cada push) ni severidad (puede cambiar
    entre revisores); el titulo describe el problema.
    """
    tokens = " ".join(sorted(norm_tokens(finding.get("title", ""))))
    raw = f"{str(finding.get('file', '')).lower()}|{tokens}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def format_inline(f):
    lines = [f"**{f['severity']}** {f['title']}", "",
             f"**Escenario:** {f['scenario']}"]
    if f.get("evidence"):
        lines += ["", f"**Evidencia:** {f['evidence']}"]
    if f.get("fix"):
        lines += ["", f"**Arreglo:** {f['fix']}"]
    if f.get("check"):
        lines += ["", f"**Comprobar:** {f['check']}"]
    meta = f"verdict: {f.get('verdict', 'uncertain')}"
    if f.get("sources"):
        meta += f" · fuentes: {','.join(f['sources'])}"
    meta += f" · confianza: {f.get('confidence', 0):.2f}"
    lines += ["", f"_{meta}_"]
    suggestion = (f.get("suggestion") or "").strip("\n")
    if suggestion and f.get("suggestion_valid"):
        lines += ["", "```suggestion", suggestion, "```"]
    lines += ["", f"<!-- revisor-pr:fp={fingerprint(f)} -->"]
    return "\n".join(lines)


def _default_transport(method, url, headers, payload):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read().decode(errors="replace")
            return r.status, json.loads(body) if body else None
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[-300:]
        raise GitHubError(f"GitHub API {method} HTTP {e.code}: {body}")
    except Exception as e:  # red, DNS, timeout
        raise GitHubError(f"GitHub API {method}: "
                          f"{type(e).__name__}: {e}"[:300])


class GitHubClient:
    """Cliente minimo; transport inyectable para tests mock."""

    def __init__(self, token, repo_slug, api_url="https://api.github.com",
                 transport=None):
        self.token = token
        self.repo = repo_slug  # owner/name
        self.api = api_url.rstrip("/")
        self.transport = transport or _default_transport

    def request(self, method, path, payload=None):
        headers = {"Accept": "application/vnd.github+json",
                   "Authorization": f"Bearer {self.token}",
                   "X-GitHub-Api-Version": "2022-11-28",
                   "Content-Type": "application/json"}
        status, data = self.transport(method, self.api + path,
                                      headers, payload)
        if status >= 400:
            raise GitHubError(f"GitHub API {method} {path} HTTP {status}")
        return data

    def _paginate(self, path):
        out, page = [], 1
        while True:
            sep = "&" if "?" in path else "?"
            batch = self.request(
                "GET", f"{path}{sep}per_page=100&page={page}") or []
            out += batch
            if len(batch) < 100:
                return out
            page += 1

    def existing_fingerprints(self, pr):
        comments = self._paginate(
            f"/repos/{self.repo}/pulls/{pr}/comments")
        fps = set()
        for c in comments:
            m = _FP_RE.search(c.get("body") or "")
            if m:
                fps.add(m.group(1))
        return fps

    def upsert_summary(self, pr, body):
        """Sticky: edita el resumen anterior si existe; si no, crea."""
        if SUMMARY_MARKER not in body:
            body = SUMMARY_MARKER + "\n" + body
        comments = self._paginate(
            f"/repos/{self.repo}/issues/{pr}/comments")
        for c in comments:
            if SUMMARY_MARKER in (c.get("body") or ""):
                self.request(
                    "PATCH",
                    f"/repos/{self.repo}/issues/comments/{c['id']}",
                    {"body": body})
                return "updated"
        self.request("POST", f"/repos/{self.repo}/issues/{pr}/comments",
                     {"body": body})
        return "created"

    def create_review(self, pr, commit_id, comments, body):
        """Una unica review con todos los inline. Sin comentarios no
        se llama: nada de reviews vacias en cada push."""
        if not comments:
            return None
        payload = {"event": "COMMENT", "body": body,
                   "comments": comments}
        if commit_id:
            payload["commit_id"] = commit_id
        return self.request(
            "POST", f"/repos/{self.repo}/pulls/{pr}/reviews", payload)

    def fetch_learnings(self, pr):
        """Reacciones + hilos resueltos de comentarios propios.

        REST no expone si un hilo esta resuelto; GraphQL si.
        """
        owner, _, name = self.repo.partition("/")
        query = """
        query($owner:String!,$name:String!,$pr:Int!){
          repository(owner:$owner,name:$name){
            pullRequest(number:$pr){
              reviewThreads(first:100){nodes{
                isResolved
                comments(first:20){nodes{
                  body
                  reactions(first:20){nodes{content}}
                }}
              }}
            }
          }
        }"""
        data = self.request("POST", "/graphql", {
            "query": query,
            "variables": {"owner": owner, "name": name, "pr": int(pr)}})
        if isinstance(data, dict) and data.get("errors"):
            raise GitHubError(f"GraphQL: {data['errors']}"[:300])
        threads = (data["data"]["repository"]["pullRequest"]
                   ["reviewThreads"]["nodes"])
        return summarize_threads(threads)


_POSITIVE = {"THUMBS_UP", "HEART", "HOORAY", "ROCKET"}
_NEGATIVE = {"THUMBS_DOWN", "CONFUSED"}


def summarize_threads(threads):
    """Senales de corridas anteriores, solo de comentarios propios.

    Resuelto suele ser "arreglado o aceptado"; pulgar abajo es la
    senal fuerte de falso positivo. No se afirma mas de lo que hay.
    """
    out = {"hilos_propios": 0, "resueltos": 0, "positivos": 0,
           "negativos": 0, "titulos_rechazados": [],
           "titulos_aceptados": []}
    for thread in threads or []:
        nodes = ((thread.get("comments") or {}).get("nodes")) or []
        own = [c for c in nodes if _FP_RE.search(c.get("body") or "")]
        if not own:
            continue
        out["hilos_propios"] += 1
        title_m = _TITLE_RE.search(own[0].get("body") or "")
        title = title_m.group(1).strip()[:120] if title_m else ""
        reactions = []
        for c in own:
            reactions += [r.get("content") for r in
                          ((c.get("reactions") or {}).get("nodes") or [])]
        pos = sum(1 for r in reactions if r in _POSITIVE)
        neg = sum(1 for r in reactions if r in _NEGATIVE)
        out["positivos"] += pos
        out["negativos"] += neg
        if thread.get("isResolved"):
            out["resueltos"] += 1
        if title and neg > pos:
            out["titulos_rechazados"].append(title)
        elif title and (pos > neg or thread.get("isResolved")):
            out["titulos_aceptados"].append(title)
    out["titulos_rechazados"] = out["titulos_rechazados"][:5]
    out["titulos_aceptados"] = out["titulos_aceptados"][:5]
    return out


def learnings_prompt(learnings):
    if not learnings or not learnings.get("hilos_propios"):
        return ""
    lines = ["## Aprendizajes de revisiones anteriores en este PR",
             f"Hilos propios: {learnings['hilos_propios']} · "
             f"resueltos: {learnings['resueltos']} · "
             f"reacciones positivas: {learnings['positivos']} · "
             f"negativas: {learnings['negativos']}."]
    if learnings["titulos_rechazados"]:
        lines.append("Marcados con pulgar abajo (probable falso "
                     "positivo; no repitas ese patron sin evidencia "
                     "nueva y fuerte): "
                     + "; ".join(learnings["titulos_rechazados"]))
    if learnings["titulos_aceptados"]:
        lines.append("Aceptados o resueltos antes (ese tipo de "
                     "hallazgo si vale): "
                     + "; ".join(learnings["titulos_aceptados"]))
    return "\n".join(lines)


def publish(client, pr, commit_id, findings, commentable, summary_fn):
    """Publica inline (una review) + resumen sticky editable.

    commentable: {archivo: set(lineas RIGHT del diff)}. Un hallazgo
    fuera del diff no puede ser inline (GitHub devuelve 422 y tumba
    la review entera): va solo en el resumen.
    summary_fn(counts) -> cuerpo del resumen sticky.
    """
    findings = list(findings)[:MAX_FINDINGS]
    existing = client.existing_fingerprints(pr)
    queued, seen = [], set()
    counts = {"inline_publicados": 0, "duplicados_omitidos": 0,
              "solo_resumen": 0, "resumen": None}
    for f in findings:
        fp = fingerprint(f)
        if fp in existing or fp in seen:
            counts["duplicados_omitidos"] += 1
            continue
        seen.add(fp)
        lines = commentable.get(f["file"]) or set()
        end = int(f.get("end_line") or f["line"])
        if f["line"] not in lines or end not in lines:
            counts["solo_resumen"] += 1
            continue
        comment = {"path": f["file"], "line": end, "side": "RIGHT",
                   "body": format_inline(f)}
        if end > f["line"]:
            comment["start_line"] = f["line"]
            comment["start_side"] = "RIGHT"
        queued.append(comment)
    if queued:
        client.create_review(
            pr, commit_id, queued,
            f"revisor-pr: {len(queued)} hallazgo(s) inline. "
            "Resumen completo en el comentario sticky.")
        counts["inline_publicados"] = len(queued)
    counts["resumen"] = client.upsert_summary(pr, summary_fn(counts))
    return counts
