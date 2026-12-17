"""Capas de contexto opcionales. Cada una se usa solo si la herramienta
esta instalada en el runner; si falta, se anota y se sigue. Ninguna
capa bloquea la revision.

- ast-grep: referencias estructurales de simbolos tocados.
- scip-typescript: indice SCIP si existe index.scip en el repo.
- Volar v2 (@vue/language-server) y Kotlin LSP: cliente LSP headless
  (lsp.py) con call hierarchy/references y grafo con confianza por
  arista (exacta LSP vs heuristica); timeouts degradan a heuristica.
La capa siempre activa es el paquete determinista de core.py
(diff + unidad envolvente + llamadores a 1 salto + checklist).
"""
import os
import shutil
import subprocess

from . import lsp


def _run(cmd, cwd, timeout=60):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True,
                           text=True, timeout=timeout)
        return r.stdout.strip()[:4000]
    except Exception:
        return ""


def collect(repo, symbols, files=None):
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
    if os.path.exists(os.path.join(repo, "index.scip")):
        notes.append("scip-typescript: index.scip presente")
        extra.append("Hay index.scip (referencias exactas TS) en el repo.")
    else:
        notes.append("scip-typescript: sin index.scip (opcional, ver docs)")
    graph, lsp_notes = lsp.collect_graph(repo, symbols, files)
    notes += lsp_notes
    rendered = graph.render()
    if rendered:
        extra.append(rendered)
    return notes, "\n".join(extra)
