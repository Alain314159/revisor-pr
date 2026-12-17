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

from . import layers, providers
from .core import (REFUTE_PROMPT, REVIEW_PROMPT, build_package, dedup,
                   parse_json, valid_finding)


def review_one(name, pkg, files, timeout, call_fn=None):
    call_fn = call_fn or providers.call
    text, secs, err = call_fn(name, REVIEW_PROMPT + pkg, timeout)
    data = parse_json(text)
    findings = []
    if data:
        for f in data.get("findings", []):
            v = valid_finding(f, files)
            if v:
                v["sources"] = [name]
                findings.append(v)
    return name, findings, secs, err, bool(data)


def refute(findings, pkg, timeout, names, call_fn=None):
    call_fn = call_fn or providers.call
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
    lines += ["", "Capas: " + "; ".join(result["capas"])]
    return "\n".join(lines) + "\n"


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
    import re
    symbols = []
    for m in re.finditer(r"\b(?:fun|class|function|def)\s+([A-Za-z_]\w{2,})", pkg):
        if m.group(1) not in symbols:
            symbols.append(m.group(1))
    notes, extra = layers.collect(repo, symbols)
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
    findings.sort(key=lambda f: (f["severity"], -f["confidence"]))
    kept = [f for f in findings if f["verdict"] != "rejected"]
    severities = {s.strip() for s in fail_on.split(",") if s.strip()}
    blocking = [f for f in kept if f["severity"] in severities]
    result = {"verificado": False, "base": base, "head": head,
              "archivos": files, "paquete_chars": len(pkg), "capas": notes,
              "revisores": meta, "refutacion": refute_info,
              "crudos": len(raw), "tras_dedup": len(findings),
              "rechazados": len(findings) - len(kept),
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
