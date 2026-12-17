"""Backtest publico y reproducible de revisor-pr.

Corre el pipeline real (paquete determinista -> revision -> dedup ->
refutacion cruzada) sobre `bench/cases.json`: cambios con fallos
plantados/conocidos y casos limpios, y mide recall/precision por
proveedor en solitario y por la combinacion completa.

    PYTHONPATH=src python3 -m revisor_pr.bench --dry-run
    GEMINI_API_KEY=... GLM_API_KEY=... \
        PYTHONPATH=src python3 -m revisor_pr.bench --repeat 3 \
        --json bench/results.json --markdown bench/results.md

Sin claves no se llama a nadie: --dry-run valida el dataset y cuenta
las llamadas que haria. Metodologia y limites: docs/benchmark.md.
Solo stdlib.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import unicodedata

from . import providers
from .core import build_package, dedup
from .runner import refute, review_one

DEFAULT_CASES = os.path.join(os.path.dirname(__file__), "..", "..",
                             "bench", "cases.json")
CATEGORIES = {
    "recreacion", "ventana-fuente", "caminos-alternos",
    "estado-mostrado", "entradas-vacias", "centinelas",
    "tipos-unidades", "tests", "concurrencia", "errores-permisos",
    "logica", "seguridad",
}


# ---------------------------------------------------------------- dataset
def load_cases(path=DEFAULT_CASES):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    cases = data["casos"] if isinstance(data, dict) else data
    validate_cases(cases)
    return cases


def validate_cases(cases):
    """Falla ruidosamente si el dataset esta roto (verdad de terreno)."""
    ids = set()
    for c in cases:
        cid = c.get("id")
        if not cid or cid in ids:
            raise ValueError(f"id duplicado o ausente: {cid!r}")
        ids.add(cid)
        if c.get("category") not in CATEGORIES:
            raise ValueError(f"{cid}: categoria desconocida "
                             f"{c.get('category')!r}")
        if c["base"] == c["head"]:
            raise ValueError(f"{cid}: base == head, no hay diff")
        for e in c.get("expected", []):
            if e["severity"] not in ("P1", "P2", "P3"):
                raise ValueError(f"{cid}: severidad mala {e['severity']}")
            if e["file"] not in c["head"]:
                raise ValueError(f"{cid}: {e['file']} no esta en head")
            n = len(c["head"][e["file"]].splitlines())
            if not 1 <= e["line"] <= n:
                raise ValueError(f"{cid}: linea {e['line']} fuera de "
                                 f"{e['file']} (1..{n})")
            if not e.get("keywords"):
                raise ValueError(f"{cid}: esperado sin keywords")
    return cases


def materialize(case, root):
    """Repo git temporal con base y head como dos commits."""
    repo = os.path.join(root, case["id"])
    os.makedirs(repo)
    env = {**os.environ, "GIT_AUTHOR_NAME": "bench",
           "GIT_AUTHOR_EMAIL": "bench@local",
           "GIT_COMMITTER_NAME": "bench",
           "GIT_COMMITTER_EMAIL": "bench@local"}

    def git(*args):
        subprocess.run(["git", "-C", repo, *args], check=True,
                       capture_output=True, env=env)

    def write(files):
        for path, content in files.items():
            full = os.path.join(repo, path)
            if content is None:
                if os.path.exists(full):
                    os.remove(full)
                continue
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(content)

    git("init", "-q", "-b", "main")
    write(case["base"])
    git("add", "-A")
    git("commit", "-qm", "base")
    write(case["head"])
    git("add", "-A")
    git("commit", "-qm", "head")
    return repo


# ---------------------------------------------------------------- scoring
def _norm(text):
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def _keyword_hits(finding, keywords):
    """(fuertes, normales) presentes en titulo+escenario+evidencia.

    Keyword con prefijo '!' es fuerte: basta una. Sin prefijo hacen
    falta dos distintas, para que una palabra comun no fabrique un TP.
    """
    blob = _norm(" ".join(str(finding.get(k, "")) for k in
                          ("title", "scenario", "evidence", "fix")))
    strong = normal = 0
    for kw in keywords:
        is_strong = kw.startswith("!")
        needle = _norm(kw.lstrip("!"))
        if needle and needle in blob:
            if is_strong:
                strong += 1
            else:
                normal += 1
    return strong, normal


def match_score(finding, expected):
    """0 = no casa; mayor = casa mejor (para emparejar sin duplicar)."""
    if os.path.basename(str(finding.get("file", ""))) != \
            os.path.basename(expected["file"]):
        return 0
    dist = abs(int(finding.get("line") or 0) - expected["line"])
    if dist > expected.get("tolerance", 4):
        return 0
    strong, normal = _keyword_hits(finding, expected["keywords"])
    if not strong and normal < 2:
        return 0
    return 100 - dist + 10 * strong + normal


def score_case(findings, expected):
    """Emparejamiento voraz por puntuacion: un hallazgo, un esperado."""
    pairs = sorted(
        ((match_score(f, e), fi, ei)
         for fi, f in enumerate(findings)
         for ei, e in enumerate(expected)),
        reverse=True)
    used_f, used_e, matched = set(), set(), []
    for score, fi, ei in pairs:
        if score and fi not in used_f and ei not in used_e:
            used_f.add(fi)
            used_e.add(ei)
            matched.append({"finding": fi, "expected": ei,
                            "score": score})
    return {
        "tp": len(matched),
        "fp": len(findings) - len(used_f),
        "fn": len(expected) - len(used_e),
        "matched": matched,
        "false_positives": [findings[i] for i in range(len(findings))
                            if i not in used_f],
        "missed": [expected[i] for i in range(len(expected))
                   if i not in used_e],
    }


def wilson(k, n, z=1.96):
    """Intervalo de Wilson 95%: con N pequeno, el % solo engana."""
    if not n:
        return (None, None)
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def metrics(tp, fp, fn):
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = (2 * precision * recall / (precision + recall)
          if precision and recall else None)
    return {"tp": tp, "fp": fp, "fn": fn,
            "precision": precision, "recall": recall, "f1": f1,
            "precision_ci95": wilson(tp, tp + fp),
            "recall_ci95": wilson(tp, tp + fn)}


# ---------------------------------------------------------------- running
def _result(case, names, raw_by_name, meta, pkg, timeout, call_fn):
    """Deriva una configuracion de las revisiones ya hechas.

    Solo y combo comparten las mismas revisiones crudas (comparacion
    pareada y mitad de llamadas): el combo solo anade dedup y
    refutacion. Si algun proveedor de la configuracion fallo o no
    parseo, el caso se marca error y sale de los denominadores: una
    cuota agotada no es un fallo de recall, pero se cuenta y publica.
    """
    errors = [f"{n}: {meta[n]['error'] or 'JSON no parseable'}"
              for n in names
              if meta[n]["error"] or not meta[n]["parse_ok"]]
    base = {"case": case["id"], "category": case["category"],
            "revisores": {n: meta[n] for n in names}}
    if errors:
        return {**base, "error": "; ".join(errors), "findings": [],
                "score": None}
    raw = [dict(f) for n in names for f in raw_by_name[n]]
    findings = dedup(raw)
    rejected = 0
    if len(names) > 1 and findings:
        refute(findings, pkg, timeout, names, call_fn=call_fn)
        kept = [f for f in findings if f.get("verdict") != "rejected"]
        rejected = len(findings) - len(kept)
        findings = kept
    return {**base, "error": None, "findings": findings,
            "crudos": len(raw), "rechazados_refutacion": rejected,
            "score": score_case(findings, case.get("expected", []))}


def run_config(case, pkg, files, names, timeout, call_fn=None):
    """Una configuracion suelta (1 proveedor = solo; 2+ = pipeline)."""
    raw_by_name, meta = {}, {}
    for name in names:
        _, findings, secs, err, ok = review_one(
            name, pkg, files, timeout, call_fn=call_fn, idx=len(raw_by_name), total=len(all_names))
        raw_by_name[name] = findings
        meta[name] = {"hallazgos": len(findings), "segundos": secs,
                      "error": err, "parse_ok": ok}
    return _result(case, names, raw_by_name, meta, pkg, timeout,
                   call_fn)


def aggregate(results):
    """Micro-promedio sobre casos x repeticiones sin error."""
    tp = sum(r["score"]["tp"] for r in results if r["score"])
    fp = sum(r["score"]["fp"] for r in results if r["score"])
    fn = sum(r["score"]["fn"] for r in results if r["score"])
    out = metrics(tp, fp, fn)
    out["casos"] = len(results)
    out["errores"] = sum(1 for r in results if r["error"])
    out["segundos"] = round(sum(
        m["segundos"] for r in results
        for m in r["revisores"].values()), 1)
    by_cat = {}
    for r in results:
        if not r["score"]:
            continue
        c = by_cat.setdefault(r["category"], [0, 0, 0])
        c[0] += r["score"]["tp"]
        c[1] += r["score"]["fp"]
        c[2] += r["score"]["fn"]
    out["por_categoria"] = {k: metrics(*v) for k, v in
                            sorted(by_cat.items())}
    return out


def run_bench(cases, configs, repeat=1, budget=42000, timeout=240,
              call_fn=None, log=print):
    """configs: {etiqueta: [proveedores]}.

    Cada proveedor revisa cada caso una vez por repeticion; solo y
    combo se derivan de esas mismas revisiones. El paquete se
    construye una vez por caso.
    """
    packages = {}
    with tempfile.TemporaryDirectory() as root:
        for case in cases:
            repo = materialize(case, root)
            packages[case["id"]] = build_package(
                repo, "HEAD~1", "HEAD", budget)
    all_names = sorted({n for v in configs.values() for n in v},
                       key=lambda n: providers.AUTO_ORDER.index(n)
                       if n in providers.AUTO_ORDER else 99)
    per_config = {label: [] for label in configs}
    for rep in range(repeat):
        for case in cases:
            pkg, files = packages[case["id"]]
            raw_by_name, meta = {}, {}
            for name in all_names:
                _, findings, secs, err, ok = review_one(
                    name, pkg, files, timeout, call_fn=call_fn, idx=len(raw_by_name), total=len(all_names))
                raw_by_name[name] = findings
                meta[name] = {"hallazgos": len(findings),
                              "segundos": secs, "error": err,
                              "parse_ok": ok}
            for label, names in configs.items():
                r = _result(case, names, raw_by_name, meta, pkg,
                            timeout, call_fn)
                r["repeticion"] = rep
                per_config[label].append(r)
                log(f"[{label}] {case['id']}: " + (
                    f"ERROR {r['error']}" if r["error"] else
                    f"TP={r['score']['tp']} FP={r['score']['fp']} "
                    f"FN={r['score']['fn']}"))
    return {"casos": len(cases),
            "esperados": sum(len(c.get("expected", [])) for c in cases),
            "limpios": sum(1 for c in cases if not c.get("expected")),
            "repeticiones": repeat,
            "configuraciones": {
                label: {"proveedores": names,
                        "resumen": aggregate(per_config[label]),
                        "detalle": per_config[label]}
                for label, names in configs.items()}}


def configs_for(names, mode="both"):
    configs = {}
    if mode in ("solo", "both"):
        for n in names:
            configs[f"solo:{n}"] = [n]
    if mode in ("combo", "both") and len(names) > 1:
        configs["combo:" + "+".join(names)] = list(names)
    return configs


# ---------------------------------------------------------------- output
def _pct(value, ci=None):
    if value is None:
        return "—"
    text = f"{value:.0%}"
    if ci and ci[0] is not None:
        text += f" [{ci[0]:.0%}–{ci[1]:.0%}]"
    return text


def render_markdown(report):
    lines = [
        "# Backtest de revisor-pr",
        "",
        f"{report['casos']} casos ({report['esperados']} fallos "
        f"plantados/conocidos, {report['limpios']} limpios) × "
        f"{report['repeticiones']} repeticion(es). Intervalos de "
        "Wilson al 95%: con este N, el porcentaje solo engana.",
        "",
        "| Configuracion | Recall | Precision | F1 | TP | FP | FN | "
        "Errores | Segundos |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for label, cfg in report["configuraciones"].items():
        m = cfg["resumen"]
        lines.append(
            f"| `{label}` | {_pct(m['recall'], m['recall_ci95'])} | "
            f"{_pct(m['precision'], m['precision_ci95'])} | "
            f"{_pct(m['f1'])} | {m['tp']} | {m['fp']} | {m['fn']} | "
            f"{m['errores']} | {m['segundos']} |")
    lines += ["", "## Recall por categoria", "",
              "| Categoria | " + " | ".join(
                  f"`{k}`" for k in report["configuraciones"]) + " |",
              "|---|" + "---|" * len(report["configuraciones"])]
    cats = sorted({c for cfg in report["configuraciones"].values()
                   for c in cfg["resumen"]["por_categoria"]})
    for cat in cats:
        row = [cat]
        for cfg in report["configuraciones"].values():
            m = cfg["resumen"]["por_categoria"].get(cat)
            row.append(_pct(m["recall"]) if m else "—")
        lines.append("| " + " | ".join(row) + " |")
    lines += ["", "Metodologia, reglas de emparejamiento y limites: "
              "[docs/benchmark.md](../docs/benchmark.md)."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="revisor_pr.bench",
        description="Backtest recall/precision por proveedor sobre "
                    "bench/cases.json")
    ap.add_argument("--reviewers", default="auto",
                    help="auto (claves presentes) o lista: gemini,glm")
    ap.add_argument("--mode", choices=("solo", "combo", "both"),
                    default="both")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--cases", default=DEFAULT_CASES)
    ap.add_argument("--only", help="ids de caso separados por coma")
    ap.add_argument("--budget", type=int, default=42000)
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--json", help="ruta del informe JSON completo")
    ap.add_argument("--markdown", help="ruta de la tabla Markdown")
    ap.add_argument("--dry-run", action="store_true",
                    help="valida el dataset y cuenta llamadas, sin IA")
    ap.add_argument("--min-recall", type=float)
    ap.add_argument("--min-precision", type=float)
    args = ap.parse_args(argv)

    cases = load_cases(args.cases)
    if args.only:
        wanted = {x.strip() for x in args.only.split(",")}
        cases = [c for c in cases if c["id"] in wanted]
        if not cases:
            print("ningun caso coincide con --only", file=sys.stderr)
            return 1
    if args.reviewers.strip() in ("", "auto"):
        names = providers.detect(limit=0)
    else:
        names = [n.strip() for n in args.reviewers.split(",")
                 if n.strip() in providers.PROVIDERS]
    configs = configs_for(names, args.mode)
    expected = sum(len(c.get("expected", [])) for c in cases)
    clean = sum(1 for c in cases if not c.get("expected"))
    # Llamadas: revision por proveedor + 1 de refutacion por proveedor
    # del combo (si hay hallazgos; es el techo).
    providers_n = len({n for v in configs.values() for n in v})
    refute_n = max((len(v) for v in configs.values() if len(v) > 1),
                   default=0)
    calls = (providers_n + refute_n) * len(cases) * args.repeat
    print(f"dataset ok: {len(cases)} casos, {expected} fallos "
          f"esperados, {clean} limpios")
    print(f"configuraciones: {', '.join(configs) or '(ninguna)'}")
    print(f"llamadas a la IA (techo): {calls}")
    if args.dry_run:
        return 0
    if not configs:
        print("sin proveedores: pega una clave (ej. GEMINI_API_KEY) o "
              "pasa --reviewers", file=sys.stderr)
        return 1
    report = run_bench(cases, configs, repeat=args.repeat,
                       budget=args.budget, timeout=args.timeout)
    md = render_markdown(report)
    print("\n" + md)
    if args.markdown:
        with open(args.markdown, "w", encoding="utf-8") as fh:
            fh.write(md)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1,
                      default=str)
    for label, cfg in report["configuraciones"].items():
        m = cfg["resumen"]
        if args.min_recall is not None and \
                (m["recall"] or 0) < args.min_recall:
            print(f"{label}: recall bajo el minimo", file=sys.stderr)
            return 2
        if args.min_precision is not None and \
                (m["precision"] or 0) < args.min_precision:
            print(f"{label}: precision bajo el minimo", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
