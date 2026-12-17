"""Capas de contexto opcionales. Cada una se usa solo si la herramienta
esta instalada en el runner; si falta, se anota y se sigue. Ninguna
capa bloquea la revision.

- ast-grep: referencias estructurales de simbolos tocados.
- scip-typescript: indice SCIP si existe index.scip en el repo.
- Volar (@vue/language-server): deteccion; el call hierarchy completo
  requiere cliente LSP y queda como capa experimental documentada.
- Kotlin LSP: deteccion en CI; idem, experimental.
La capa siempre activa es el paquete determinista de core.py
(diff + unidad envolvente + llamadores a 1 salto + checklist).
"""
import shutil
import subprocess


def _run(cmd, cwd, timeout=60):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True,
                           text=True, timeout=timeout)
        return r.stdout.strip()[:4000]
    except Exception:
        return ""


def collect(repo, symbols):
    notes, extra = [], []
    if shutil.which("ast-grep") or shutil.which("sg"):
        sg = shutil.which("ast-grep") or shutil.which("sg")
        for sym in list(symbols)[:5]:
            out = _run([sg, "run", "-p", f"{sym}($$$)", "--json=compact"], repo)
            if out and out != "[]":
                extra.append(f"ast-grep `{sym}`: {out[:1500]}")
        notes.append("ast-grep: activo")
    else:
        notes.append("ast-grep: no instalado (opcional)")
    import os
    if os.path.exists(os.path.join(repo, "index.scip")):
        notes.append("scip-typescript: index.scip presente")
        extra.append("Hay index.scip (referencias exactas TS) en el repo.")
    else:
        notes.append("scip-typescript: sin index.scip (opcional, ver docs)")
    for tool, label in (("vue-language-server", "Volar"),
                        ("kotlin-lsp", "Kotlin LSP")):
        notes.append(f"{label}: {'detectado' if shutil.which(tool) else 'no instalado (opcional, ver docs)'}")
    return notes, "\n".join(extra)
