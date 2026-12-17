"""Consenso multi-revisor, agentes por hipotesis, router de esfuerzo,
filtro de precision y learnings en repo."""
import json, os

HYPOTHESES = [
    ("ciclo-vida", "recreacion de actividad, proceso muerto, estado "
     "pendiente que se pierde, callbacks tardios"),
    ("caminos-alternos", "shuffle/regenerar/cache/busqueda/atajos que "
     "saltan la regla nueva; estado ya mostrado que no se actualiza"),
    ("bordes-ui", "ventana baja, landscape, fuente grande, dialogos "
     "sin scroll, alturas fijas"),
    ("datos", "vacios, nulos, centinelas unknown/-1, tipos, MIME, "
     "unidades, redondeos, duplicados"),
    ("concurrencia", "doble toque, emisiones iniciales, escrituras "
     "fuera de orden, TOCTOU"),
]

def hypothesis_prompt(idx):
    name, focus = HYPOTHESES[idx % len(HYPOTHESES)]
    return (f"\n\n## Hipotesis asignada: {name}\nCaza SOLO esta clase: "
            f"{focus}. Maximo 5 hallazgos, cada uno con escenario "
            "reproducible paso a paso y test que fallaria; sin "
            "escenario, no lo reportes.\n")

def effort(names, files, pkg_chars):
    """Router: diff pequeno 1 revisor basta; grande/riesgo, todos."""
    risk = any(any(k in f.lower() for k in
                   ("auth", "pay", "crypto", "sync", "db", "migration"))
               for f in files)
    if len(files) <= 2 and pkg_chars < 8000 and not risk:
        return names[:1], "expres: diff pequeno, 1 revisor"
    if risk or len(files) > 15:
        return names, "profundo: riesgo o diff grande, todos + hipotesis"
    return names[:2], "estandar: 2 revisores"

def consensus(findings, votes):
    """votes: {idx: [(revisor, verdict)]}. Mayoria ponderada."""
    for i, f in enumerate(findings):
        vs = votes.get(i, [])
        conf = sum(1 for _, v in vs if v == "confirmed")
        rej = sum(1 for _, v in vs if v == "rejected")
        support = len(f.get("sources", []))
        base = f.get("confidence", 0.5)
        adj = base + 0.08 * (support - 1) + 0.1 * conf - 0.25 * rej
        f["confidence"] = max(0.05, min(0.99, adj))
        f["consensus"] = {"confirmados": conf, "rechazados": rej,
                          "apoyo": support}
        if vs and rej > conf:
            f["verdict"] = "rejected"
        elif vs and conf >= 1 and rej == 0:
            f["verdict"] = "confirmed"
        elif vs:
            f["verdict"] = "uncertain"
    return findings

def precision_filter(findings):
    """Sin escenario ni evidencia no bloquea: baja a P3 incierto."""
    for f in findings:
        if not (f.get("scenario") and f.get("evidence")):
            f["severity"] = "P3"
            f["verdict"] = "uncertain"
            f["precision_filter"] = "sin escenario/evidencia: no bloquea"
    return findings

def learnings(repo):
    """Learnings en repo: .revisor-pr/learnings.md + feedback.json."""
    out = []
    md = os.path.join(repo, ".revisor-pr", "learnings.md")
    if os.path.exists(md):
        out.append(open(md, encoding="utf-8", errors="ignore").read()[:3000])
    fb = os.path.join(repo, ".revisor-pr", "feedback.json")
    if os.path.exists(fb):
        try:
            data = json.load(open(fb, encoding="utf-8"))
            bad = [k for k, v in data.items()
                   if isinstance(v, dict) and v.get("down", 0) > v.get("up", 0)]
            if bad:
                out.append("Categorias con falsos positivos historicos "
                           "(exige evidencia extra): " + ", ".join(bad[:10]))
        except Exception:
            pass
    return "\n\n".join(out)

NIT_WORDS = ("estilo", "nombre", "naming", "formato", "indent", "typo",
             "comentario", "legibilidad", "refactor menor", "nit")

def nit_filter(findings):
    """Filtro de nits: fuera estilo/nombres y baja confianza sin prueba."""
    kept, dropped = [], 0
    for f in findings:
        text = (f.get("title", "") + " " + f.get("scenario", "")).lower()
        is_nit = f.get("severity") == "P3" and any(w in text for w in NIT_WORDS)
        weak = f.get("confidence", 0) < 0.35 and not f.get("exec")
        if is_nit or weak:
            dropped += 1
        else:
            kept.append(f)
    return kept, dropped

def cost_plan(level, names, files, pkg_chars):
    """Niveles de coste: expres/estandar/profundo (auto = effort)."""
    level = (level or "auto").strip().lower()
    if level == "expres":
        return names[:1], "expres: 1 revisor, sin verificador"
    if level == "profundo":
        return names, "profundo: todos + verificador fresco"
    if level == "estandar":
        return names[:2], "estandar: hasta 2 + votacion"
    return effort(names, files, pkg_chars)

def chunks(files, size=8):
    """Troceo por archivos para diffs grandes (contexto acotado)."""
    return [files[i:i + size] for i in range(0, len(files), size)] or [[]]

def executable_gate(findings):
    """Prueba ejecutable: P1/P2 sin check ni evidencia baja a P3."""
    for f in findings:
        proof = f.get("exec") == "failed" or f.get("deterministic") \
            or (f.get("check") and f.get("evidence"))
        f["prueba_ejecutable"] = bool(proof)
        if f.get("severity") in ("P1", "P2") and not proof:
            f["severity"] = "P3"
            f["precision_filter"] = "sin prueba ejecutable: no bloquea"
    return findings
