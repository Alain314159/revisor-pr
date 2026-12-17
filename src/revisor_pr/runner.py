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

from . import layers, providers, sandbox
from .core import (REFUTE_PROMPT, REVIEW_PROMPT, build_package, dedup,
                   parse_json, valid_finding)


def review_one(name, pkg, files, timeout):
    text, secs, err = providers.call(name, REVIEW_PROMPT + pkg, timeout)
    data = parse_json(text)
    findings = []
    if data:
        for f in data.get("findings", []):
            v = valid_finding(f, files)
            if v:
                v["sources"] = [name]
                findings.append(v)
    return name, findings, secs, err, bool(data)


def refute(findings, pkg, timeout, names):
    groups = {n: [] for n in names}
    for i, f in enumerate(findings):
        others = [n for n in names if n not in f["sources"]] or names
        groups[others[0]].append(i)
    info = {}
    for name, idxs in groups.items():
        if not idxs:
            continue
        payload = json.dumps(
            [{"index": i, **{k: findings[i][k] for k in
                             ("file", "line", "severity", "title",
                              "scenario", "evidence")}} for i in idxs],
            ensure_ascii=False)
        text, secs, err = providers.call(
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
        for i in idxs:
            v = verdicts.get(i)
            findings[i]["verdict"] = v["verdict"] if v else "uncertain"
            findings[i]["verdict_reason"] = (
                str(v.get("reason", ""))[:400] if v
                else "refutador sin veredicto valido")
            findings[i]["refuter"] = name
    return info


def summary_md(result):
    lines = ["## revisor-pr", "",
             f"Archivos: {len(result['archivos'])} · "
             f"hallazgos: {len(result['hallazgos'])} · "
             f"bloqueantes: {result['bloqueantes']} · "
             f"rechazados en refutacion: {result['rechazados']}", ""]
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


def main():
    repo = os.path.abspath(os.environ.get("INPUT_REPO", "."))
    base = os.environ.get("INPUT_BASE", "origin/main")
    head = os.environ.get("INPUT_HEAD", "HEAD")
    budget = int(os.environ.get("INPUT_BUDGET", "42000"))
    timeout = int(os.environ.get("INPUT_TIMEOUT", "240"))
    fail_on = os.environ.get("INPUT_FAIL_ON", "P1,P2")
    names = [n.strip() for n in
             os.environ.get("INPUT_REVIEWERS", "gemini,glm").split(",")
             if n.strip() in providers.PROVIDERS]
    if not names:
        print("::error::sin revisores validos (gemini,glm)")
        return 1
    pkg, files = build_package(repo, base, head, budget)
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
    raw, meta = [], {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(names)) as ex:
        futs = [ex.submit(review_one, n, pkg, files, timeout) for n in names]
        for fut in concurrent.futures.as_completed(futs):
            name, findings, secs, err, ok = fut.result()
            meta[name] = {"hallazgos": len(findings), "segundos": secs,
                          "error": err, "parse_ok": ok}
            raw += findings
    findings = dedup(raw)
    refute_info = {}
    if findings and len(names) > 1:
        refute_info = refute(findings, pkg, timeout, names)
    else:
        for f in findings:
            f["verdict"] = "uncertain"
            f["verdict_reason"] = "sin refutacion (un solo revisor)"
    sandbox.attach_evidence(findings, evidence)
    findings.sort(key=lambda f: (f["severity"],
                                 f.get("exec_filter") == "deprioritized",
                                 -f["confidence"]))
    kept = [f for f in findings if f["verdict"] != "rejected"]
    severities = {s.strip() for s in fail_on.split(",") if s.strip()}
    blocking = [f for f in kept if f["severity"] in severities]
    result = {"verificado": False, "base": base, "head": head,
              "archivos": files, "paquete_chars": len(pkg), "capas": notes,
              "revisores": meta, "refutacion": refute_info,
              "crudos": len(raw), "tras_dedup": len(findings),
              "rechazados": len(findings) - len(kept),
              "tests": evidence,
              "hallazgos": kept, "bloqueantes": len(blocking)}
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
