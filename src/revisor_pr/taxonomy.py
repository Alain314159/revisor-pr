"""Taxonomia de errores: router por archivos y prompts por clase."""
import json, os

_PATH = os.path.join(os.path.dirname(__file__), "taxonomy.json")

def load():
    with open(_PATH, encoding="utf-8") as fh:
        return json.load(fh)["niveles"]

def route(files):
    """Niveles aplicables segun extensiones; logica/concurrencia/libre siempre."""
    exts = {os.path.splitext(f)[1].lower() for f in files}
    out = []
    for nivel in load():
        wanted = nivel.get("extensiones")
        if not wanted or exts & set(wanted):
            out.append(nivel)
    return out

def passes(files):
    """Pasadas IA aplicables, en orden de caza (sin determinista)."""
    return [n for n in route(files) if n["id"] != "determinista"]

def prompt_for_level(nivel):
    return (f"\n\n## Clase asignada ({nivel['id']}): {nivel['nombre']}\n"
            f"{nivel['prompt']} Clases: {', '.join(nivel['clases'])}. "
            "Caza SOLO esta clase en esta pasada; si ves otra, ignorala "
            "(otra pasada la cubre). Maximo 5 hallazgos con escenario "
            "reproducible.\n")

def prompt_for(idx, files):
    niveles = passes(files)
    return prompt_for_level(niveles[idx % len(niveles)])
