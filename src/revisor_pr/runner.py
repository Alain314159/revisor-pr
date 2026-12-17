"""Punto de entrada de la GitHub Action (no es una CLI de producto).

Lee entradas por entorno (INPUT_* de la Action), construye el paquete,
pide revision a los proveedores BYOK configurados, deduplica, refuta
en cruzado y escribe hallazgos JSON + resumen Markdown.
Exit 2 si hay P1/P2 confirmados/inciertos y fail-on lo pide.
"""
import concurrent.futures
import json
import os
import sys

from . import consensus, deterministic, github_pr, layers, providers, sandbox, taxonomy
from .core import (REFUTE_PROMPT, REVIEW_PROMPT, build_package,
                   cap_findings, commentable_lines, dedup, file_at, git,
                   parse_json, targeted_package, valid_finding,
                   validate_suggestion)


def review_one(name, pkg, files, timeout, call_fn=None, idx=0, total=1,
               level=None):
    call_fn = call_fn or providers.call
    if level is not None:
        extra = taxonomy.prompt_for_level(level)
    else:
        extra = taxonomy.prompt_for(idx, files) if total > 1 else ""
    text, secs, err = call_fn(name, REVIEW_PROMPT + pkg + extra, timeout)
    data = parse_json(text)
    findings = []
    if data:
        for f in data.get("findings", []):
            v = valid_finding(f, files)
            if v:
                v["sources"] = [name]
                findings.append(v)
    return name, findings, secs, err, bool(data)

def review_solo(name, pkg, files, timeout, call_fn=None):
    """Revisor solitario: pasadas secuenciales por clase de taxonomia.

    Antes el solitario recibia una sola pasada generica (la clase
    estrecha a un solo revisor dio 0 hallazgos en el benchmark v0.3).
    Ahora caza clase a clase, en orden, con paquete apuntado menor
    por pasada. Secuencial: respeta cuotas free (429) y cada pasada
    ve solo su clase. Devuelve (hallazgos, meta_por_pasada).
    """
    small = targeted_package(pkg)
    findings, meta = [], {}
    # Troceo: diff grande se caza por trozos de archivos; primer
    # trozo todas las clases, resto logica+libre (coste acotado).
    trozos = consensus.chunks(files)
    pasadas = []
    for ti, trozo in enumerate(trozos):
        for level in taxonomy.passes(trozo):
            if ti and level["id"] not in ("logica-bordes", "libre"):
                continue
            pasadas.append((trozo, level))
    for trozo, level in pasadas:
        _, found, secs, err, ok = review_one(
            name, small, trozo, timeout, call_fn, level=level)
        for f in found:
            f["clase"] = level["id"]
        findings += found
        meta[f"{level['id']}@{trozo[0] if trozo else ''}"] = {"hallazgos": len(found), "segundos": secs,
                             "error": err, "parse_ok": ok,
                             "paquete_chars": len(small)}
        if err and "429" in str(err):
            meta["detenido"] = "cuota 429: pasadas restantes omitidas"
            break
    return findings, meta


def refute(findings, pkg, timeout, names, call_fn=None):
    call_fn = call_fn or providers.call
    groups = {n: [] for n in names}
    for i, f in enumerate(findings):
        others = [n for n in names if n not in f["sources"]] or names
        for o in others:
            groups[o].append(i)
    info, votes = {}, {}
    def _one(item):
        name, idxs = item
        payload = json.dumps(
            [{"index": i, **{k: findings[i][k] for k in
                             ("file", "line", "severity", "title",
                              "scenario", "evidence")}} for i in idxs],
            ensure_ascii=False)
        text, secs, err = call_fn(
            name, REFUTE_PROMPT + "## Hallazgos\n" + payload +
            "\n\n## Paquete\n" + pkg, timeout)
        data = parse_json(text)
        info[name] = {"segundos": secs, "error": err, "parse_ok": bool(data)}
        verdicts = {}
        if data:
            for v in data.get("verdicts", []):
                if isinstance(v, dict) and v.get("verdict") in (
                        "confirmed", "uncertain", "rejected"):
                    verdicts[v.get("index")] = v
        return name, idxs, verdicts
    items = [(n, i) for n, i in groups.items() if i]
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(items))) as ex:
        for name, idxs, verdicts in ex.map(_one, items):
            for i in idxs:
                v = verdicts.get(i)
                findings[i]["refuter"] = name
                votes.setdefault(i, []).append(
                    (name, v["verdict"] if v else "uncertain"))
                if v and v.get("reason"):
                    findings[i]["verdict_reason"] = str(v["reason"])[:400]
    consensus.consensus(findings, votes)
    return info


def summary_md(result):
    lines = [github_pr.SUMMARY_MARKER, "## revisor-pr", "",
             f"Archivos: {len(result['archivos'])} · "
             f"hallazgos: {len(result['hallazgos'])} · "
             f"bloqueantes: {result['bloqueantes']} · "
             f"rechazados en refutacion: {result['rechazados']}", ""]
    if result.get("omitidos_por_ruido"):
        lines += [f"Anti-ruido: {result['omitidos_por_ruido']} "
                  "hallazgo(s) mas omitidos (tope 10).", ""]
    gh = result.get("github") or {}
    if gh.get("inline_publicados") is not None:
        lines += [f"Inline: {gh['inline_publicados']} publicados · "
                  f"{gh.get('duplicados_omitidos', 0)} duplicados "
                  f"omitidos · {gh.get('solo_resumen', 0)} solo en "
                  "este resumen (fuera del diff).", ""]
    for f in result["hallazgos"]:
        lines.append(f"- **{f['severity']}** `{f['file']}:{f['line']}` "
                     f"{f['title']} — {f['scenario']} "
                     f"_(verdict: {f['verdict']}, fuentes: "
                     f"{','.join(f['sources'])})_")
    if not result["hallazgos"]:
        lines.append("Sin hallazgos P1/P2/P3 que sobrevivieran la refutacion.")
    tests = result.get("tests") or {}
    if tests.get("planes"):
        r = tests["resumen"]
        lines += ["", f"Tests afectados (sandbox): {r['passed']} pasan, "
                  f"{r['failed']} fallan, {r['inconclusive']} inconclusos"]
        for f in result["hallazgos"]:
            if f.get("exec") == "failed":
                lines.append(f"- evidencia ejecutable contra "
                             f"`{f['file']}:{f['line']}`: "
                             f"{f['exec_evidence']['comando']}")
    lines += ["", "Capas: " + "; ".join(result["capas"])]
    return "\n".join(lines) + "\n"


def _truthy(value, default=True):
    if value is None or value == "":
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "si", "on")


def pr_context(repo, head):
    """(cliente, numero_pr, commit_sha, motivo_si_no) desde el entorno
    de GitHub Actions. Sin PR o sin token se revisa igual, solo no
    se publica: la revision pre-PR local sigue funcionando."""
    if not _truthy(os.environ.get("INPUT_INLINE"), True):
        return None, None, None, "inline desactivado"
    token = (os.environ.get("INPUT_GITHUB_TOKEN")
             or os.environ.get("GITHUB_TOKEN") or "")
    slug = os.environ.get("GITHUB_REPOSITORY", "")
    number = os.environ.get("INPUT_PR_NUMBER", "")
    commit = ""
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    if event_path and os.path.exists(event_path):
        try:
            with open(event_path, encoding="utf-8") as fh:
                pr = (json.load(fh) or {}).get("pull_request") or {}
            number = number or str(pr.get("number") or "")
            commit = (pr.get("head") or {}).get("sha") or ""
        except (OSError, ValueError):
            pass
    if not token:
        return None, None, None, "sin token de GitHub"
    if "/" not in slug:
        return None, None, None, "sin GITHUB_REPOSITORY"
    if not str(number).isdigit():
        return None, None, None, "no es un evento de pull request"
    if not commit:
        try:
            commit = git(repo, "rev-parse", head).strip()
        except SystemExit:
            commit = ""
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    return (github_pr.GitHubClient(token, slug, api), int(number),
            commit, None)


def main():
    repo = os.path.abspath(os.environ.get("INPUT_REPO", "."))
    base = os.environ.get("INPUT_BASE", "origin/main")
    head = os.environ.get("INPUT_HEAD", "HEAD")
    budget = int(os.environ.get("INPUT_BUDGET", "42000"))
    timeout = int(os.environ.get("INPUT_TIMEOUT", "240"))
    fail_on = os.environ.get("INPUT_FAIL_ON", "P1,P2")
    raw_names = os.environ.get("INPUT_REVIEWERS", "auto").strip()
    if raw_names in ("", "auto"):
        # Una clave basta: se usan los proveedores con secret presente
        # (maximo dos; con dos hay refutacion cruzada).
        names = providers.detect()
    else:
        names = [n.strip() for n in raw_names.split(",")
                 if n.strip() in providers.PROVIDERS]
    if not names:
        print("::error::sin revisores: pega UNA clave en secrets "
              "(ej. GEMINI_API_KEY o GLM_API_KEY) y deja reviewers: auto, "
              "o nombra proveedores validos en reviewers")
        return 1
    print(f"revisores: {','.join(names)}"
          + (" (solitario, sin refutacion)" if len(names) == 1 else ""))
    pkg, files = build_package(repo, base, head, budget)
    pkg = deterministic.redact(pkg)  # secretos fuera antes de la IA
    det_notes, det_findings = deterministic.collect(repo, files)
    learn = consensus.learnings(repo)
    if learn:
        pkg += "\n\n## Learnings del repo\n" + learn
    names, effort_note = consensus.cost_plan(
        os.environ.get("INPUT_COST_LEVEL", "auto"), names, files, len(pkg))
    print(f"esfuerzo: {effort_note}")
    import re
    symbols = []
    for m in re.finditer(r"\b(?:fun|class|function|def|const|val)\s+([A-Za-z_]\w{2,})", pkg):
        if m.group(1) not in symbols:
            symbols.append(m.group(1))
    run_tests = os.environ.get("INPUT_RUN_TESTS", "true").strip().lower() \
        in ("1", "true", "yes", "si")
    test_timeout = max(10, min(1800, int(
        os.environ.get("INPUT_TEST_TIMEOUT", "300"))))
    evidence = (sandbox.run_affected(repo, files, test_timeout)
                if run_tests else
                {"planes": [], "notas": ["run-tests desactivado"],
                 "resumen": {"passed": 0, "failed": 0, "inconclusive": 0}})
    pkg += "\n\n" + sandbox.evidence_section(evidence)
    notes, extra = layers.collect(repo, symbols, files)
    if extra:
        pkg += "\n\n## Capas extra\n" + extra
    client, pr_number, commit_sha, gh_reason = pr_context(repo, head)
    learnings, learnings_error = None, None
    if client is not None:
        try:
            learnings = client.fetch_learnings(pr_number)
            prompt_extra = github_pr.learnings_prompt(learnings)
            if prompt_extra:
                pkg += "\n\n" + prompt_extra
        except Exception as e:  # aprender nunca bloquea revisar
            learnings_error = str(e)[:300]
    pkg = targeted_package(pkg, budget)  # presupuesto duro de contexto
    raw, meta = [], {}
    if len(names) == 1:
        raw, pasadas = review_solo(names[0], pkg, files, timeout)
        meta[names[0]] = {"hallazgos": len(raw), "pasadas": pasadas,
                          "segundos": sum(v.get("segundos") or 0
                                           for v in pasadas.values()
                                           if isinstance(v, dict)),
                          "error": None, "parse_ok": True}
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(names)) as ex:
            futs = [ex.submit(review_one, n, pkg, files, timeout, None, i, len(names)) for i, n in enumerate(names)]
            for fut in concurrent.futures.as_completed(futs):
                name, findings, secs, err, ok = fut.result()
                meta[name] = {"hallazgos": len(findings), "segundos": secs,
                              "error": err, "parse_ok": ok}
                raw += findings
    findings, nits = consensus.nit_filter(
        consensus.precision_filter(dedup(raw) + det_findings))
    # Votacion, no debate: votos independientes en paralelo, sin
    # segunda ronda; verificador fresco (no es fuente) y en solitario
    # una pasada fresca del mismo proveedor solo con hallazgos+paquete
    # apuntado. Expres se salta el verificador por coste.
    refute_info = {"nits_filtrados": nits}
    if findings and not effort_note.startswith("expres"):
        refute_info.update(refute(findings, targeted_package(pkg),
                                  timeout, names))
    else:
        for f in findings:
            f["verdict"] = "uncertain"
            f["verdict_reason"] = "sin verificador (nivel expres)"
    sandbox.attach_evidence(findings, evidence)
    consensus.executable_gate(findings)
    findings.sort(key=lambda f: (f["severity"],
                                 f.get("exec_filter") == "deprioritized",
                                 -f["confidence"]))
    kept_all = [f for f in findings if f["verdict"] != "rejected"]
    severities = {s.strip() for s in fail_on.split(",") if s.strip()}
    # Bloquear se decide con TODOS; publicar, con el tope anti-ruido.
    blocking = [f for f in kept_all if f["severity"] in severities]
    try:
        max_findings = int(os.environ.get("INPUT_MAX_FINDINGS", "10"))
    except ValueError:
        max_findings = 10
    kept, omitted = cap_findings(kept_all, max_findings)
    commentable = {}
    if kept and (client is not None
                 or any(f.get("suggestion") for f in kept)):
        commentable = commentable_lines(repo, base, head)
    for f in kept:  # sugerencia solo si aplica limpio
        ok, reason = validate_suggestion(
            f, file_at(repo, head, f["file"]),
            commentable.get(f["file"], set()))
        f["suggestion_valid"] = ok
        if not ok and f.get("suggestion"):
            f["suggestion_rejected"] = reason
            f["suggestion"] = ""
    result = {"verificado": False, "base": base, "head": head,
              "archivos": files, "paquete_chars": len(pkg), "capas": notes + det_notes, "esfuerzo": effort_note,
              "revisores": meta, "refutacion": refute_info,
              "crudos": len(raw), "tras_dedup": len(findings),
              "rechazados": len(findings) - len(kept_all),
              "tests": evidence,
              "hallazgos": kept, "hallazgos_totales": len(kept_all),
              "omitidos_por_ruido": omitted,
              "bloqueantes": len(blocking),
              "aprendizajes": learnings,
              "aprendizajes_error": learnings_error,
              "github": {"publicado": False, "motivo": gh_reason}}
    if client is not None:
        try:
            counts = github_pr.publish(
                client, pr_number, commit_sha, kept, commentable,
                lambda c: summary_md({**result, "github": c}))
            result["github"] = {"publicado": True, "pr": pr_number,
                                **counts}
        except Exception as e:  # publicar no tapa el veredicto
            result["github"] = {"publicado": False,
                                "motivo": str(e)[:300]}
    out = os.environ.get("INPUT_OUTPUT", "revisor-pr.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    md = summary_md(result)
    print(md)
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as fh:
            fh.write(md)
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as fh:
            fh.write(f"findings={len(kept)}\nblocking={len(blocking)}\n"
                     f"output={out}\n")
    return 2 if blocking else 0


if __name__ == "__main__":
    sys.exit(main())
