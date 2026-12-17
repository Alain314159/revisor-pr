"""Cliente LSP headless (JSON-RPC sobre stdio) para Volar v2 y Kotlin.

Sin dependencias: framing Content-Length, peticiones con id, respuestas
a peticiones del servidor (workspace/configuration y similares) y
timeouts por peticion y totales. Si el servidor no esta, tarda, crashea
o no soporta call hierarchy, se degrada: references si puede y, en
ultimo caso, aristas heuristicas por regex. Nunca bloquea la revision.

El resultado es un grafo llamador -> llamado con confianza por arista:
- 0.98 exacta LSP callHierarchy (incoming/outgoing)
- 0.90 exacta LSP references (referencia real, no siempre llamada)
- 0.45 heuristica (regex/git grep: puede ser comentario, string u
  homonimo en otro ambito)
Al fusionar, una arista heuristica confirmada por LSP sube a la
confianza exacta y conserva ambas fuentes.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from dataclasses import dataclass, field

CONF_CALL_HIERARCHY = 0.98
CONF_REFERENCES = 0.90
CONF_HEURISTIC = 0.45

LANG_BY_EXT = {
    ".vue": "vue", ".ts": "typescript", ".tsx": "typescriptreact",
    ".js": "javascript", ".jsx": "javascriptreact", ".mjs": "javascript",
    ".kt": "kotlin", ".kts": "kotlin",
}
VUE_EXTS = (".vue", ".ts", ".tsx", ".js", ".jsx", ".mjs")
KOTLIN_EXTS = (".kt", ".kts")
SCAN_EXTS = VUE_EXTS + KOTLIN_EXTS + (".java", ".py")
PRUNE_DIRS = {".git", "node_modules", "dist", "build", ".gradle",
              "__pycache__", ".next", "target", "out"}


class LspError(Exception):
    pass


class LspTimeout(LspError):
    pass


# ---------------------------------------------------------------- grafo
@dataclass
class Edge:
    src: str
    dst: str
    kind: str
    confidence: float
    sources: list = field(default_factory=list)
    file: str = ""
    line: int = 0

    def to_dict(self):
        return {"from": self.src, "to": self.dst, "kind": self.kind,
                "confidence": self.confidence, "sources": list(self.sources),
                "file": self.file, "line": self.line}


class Graph:
    def __init__(self):
        self.nodes = {}   # id -> {name, file, line}
        self.edges = {}   # (src, dst) -> Edge

    def add_node(self, node_id, name, file="", line=0):
        node = self.nodes.setdefault(node_id, {"name": name, "file": file,
                                               "line": line})
        if file and not node["file"]:
            node.update(file=file, line=line)
        return node_id

    def symbol_node(self, name, file="", line=0):
        return self.add_node(f"sym:{name}", name, file, line)

    def site_node(self, name, file, line):
        return self.add_node(f"{file}:{line}", name, file, line)

    def add_edge(self, src, dst, kind, confidence, source, file="", line=0):
        if src == dst:
            return None
        key = (src, dst)
        edge = self.edges.get(key)
        if edge is None:
            edge = Edge(src, dst, kind, confidence, [source], file, line)
            self.edges[key] = edge
            return edge
        if source not in edge.sources:
            edge.sources.append(source)
        if confidence > edge.confidence:  # la exacta pisa a la heuristica
            edge.kind, edge.confidence = kind, confidence
            if file:
                edge.file, edge.line = file, line
        return edge

    def sorted_edges(self):
        return sorted(self.edges.values(),
                      key=lambda e: (-e.confidence, e.src, e.dst))

    def to_dict(self):
        return {"nodes": self.nodes,
                "edges": [e.to_dict() for e in self.sorted_edges()]}

    def _label(self, node_id):
        node = self.nodes.get(node_id, {"name": node_id})
        if node.get("file"):
            return f"{node['name']} ({node['file']}:{node['line']})"
        return node["name"]

    def render(self, max_edges=40, max_chars=6000):
        edges = self.sorted_edges()
        if not edges:
            return ""
        lines = ["Grafo de llamadas/referencias (confianza por arista: "
                 ">=0.90 exacta LSP, 0.45 heuristica regex):"]
        for e in edges[:max_edges]:
            where = f" en {e.file}:{e.line}" if e.file else ""
            lines.append(
                f"- {self._label(e.src)} -> {self._label(e.dst)} "
                f"[{e.kind}, confianza {e.confidence:.2f}, "
                f"{'+'.join(e.sources)}]{where}")
        if len(edges) > max_edges:
            lines.append(f"- ... y {len(edges) - max_edges} aristas mas")
        return "\n".join(lines)[:max_chars]


# ------------------------------------------------------------- cliente
class LspClient:
    """JSON-RPC 2.0 con framing LSP sobre el stdio del servidor."""

    def __init__(self, cmd, cwd, env=None):
        self.cmd, self.cwd = list(cmd), cwd
        self.proc = subprocess.Popen(
            self.cmd, cwd=cwd, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**os.environ, **(env or {})})
        self._next_id = 0
        self._pending = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self.stderr_tail = []
        self.capabilities = {}
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        threading.Thread(target=self._drain_stderr, daemon=True).start()

    # -- transporte
    def _send(self, payload):
        body = json.dumps(payload).encode("utf-8")
        with self._write_lock:
            try:
                self.proc.stdin.write(
                    b"Content-Length: %d\r\n\r\n" % len(body) + body)
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError) as exc:
                raise LspError(f"servidor LSP cerrado: {exc}") from exc

    def _read_message(self):
        headers = {}
        while True:
            line = self.proc.stdout.readline()
            if not line:
                return None
            line = line.strip()
            if not line:
                break
            if b":" in line:
                k, v = line.split(b":", 1)
                headers[k.strip().lower()] = v.strip()
        length = int(headers.get(b"content-length", b"0"))
        if length <= 0:
            return None
        body = b""
        while len(body) < length:
            chunk = self.proc.stdout.read(length - len(body))
            if not chunk:
                return None
            body += chunk
        return json.loads(body.decode("utf-8"))

    def _drain_stderr(self):
        try:
            for line in self.proc.stderr:
                self.stderr_tail.append(
                    line.decode("utf-8", "replace").rstrip())
                del self.stderr_tail[:-20]
        except (OSError, ValueError):
            pass

    def _read_loop(self):
        try:
            while True:
                msg = self._read_message()
                if msg is None:
                    break
                if "method" in msg and "id" in msg:
                    self._answer_server_request(msg)
                elif "id" in msg:
                    with self._lock:
                        slot = self._pending.pop(msg["id"], None)
                    if slot:
                        slot["msg"] = msg
                        slot["event"].set()
                # notificaciones (diagnostics, $/progress...): se ignoran
        except (OSError, ValueError):
            pass
        finally:
            with self._lock:
                pending, self._pending = self._pending, {}
            for slot in pending.values():
                slot["msg"] = {"error": {"message": "servidor LSP termino"}}
                slot["event"].set()

    def _answer_server_request(self, msg):
        method, params = msg["method"], msg.get("params") or {}
        if method == "workspace/configuration":
            items = params.get("items") or []
            result = [None] * len(items)
        elif method == "workspace/applyEdit":
            result = {"applied": False}
        elif method in ("client/registerCapability",
                        "client/unregisterCapability",
                        "window/workDoneProgress/create",
                        "workspace/semanticTokens/refresh",
                        "workspace/codeLens/refresh"):
            result = None
        else:
            try:
                self._send({"jsonrpc": "2.0", "id": msg["id"],
                            "error": {"code": -32601,
                                      "message": f"no soportado: {method}"}})
            except LspError:
                pass
            return
        try:
            self._send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        except LspError:
            pass

    # -- API
    def request(self, method, params=None, timeout=30):
        if timeout <= 0:
            raise LspTimeout(f"{method}: sin presupuesto de tiempo")
        with self._lock:
            self._next_id += 1
            req_id = self._next_id
            slot = {"event": threading.Event(), "msg": None}
            self._pending[req_id] = slot
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method,
                    "params": params or {}})
        if not slot["event"].wait(timeout):
            with self._lock:
                self._pending.pop(req_id, None)
            raise LspTimeout(f"{method}: timeout tras {timeout:.1f}s")
        msg = slot["msg"] or {}
        if "error" in msg:
            err = msg["error"] or {}
            raise LspError(f"{method}: {err.get('message', err)}")
        return msg.get("result")

    def notify(self, method, params=None):
        self._send({"jsonrpc": "2.0", "method": method,
                    "params": params or {}})

    def initialize(self, root, initialization_options=None, timeout=60):
        root_uri = path_to_uri(root)
        result = self.request("initialize", {
            "processId": os.getpid(),
            "rootUri": root_uri,
            "workspaceFolders": [{"uri": root_uri,
                                  "name": os.path.basename(root) or "repo"}],
            "capabilities": {
                "workspace": {"configuration": True,
                              "workspaceFolders": True},
                "window": {"workDoneProgress": True},
                "textDocument": {
                    "synchronization": {"didOpen": True, "didClose": True},
                    "callHierarchy": {"dynamicRegistration": False},
                    "references": {"dynamicRegistration": False},
                    "documentSymbol": {
                        "hierarchicalDocumentSymbolSupport": True},
                },
            },
            "initializationOptions": initialization_options or {},
        }, timeout=timeout)
        self.capabilities = (result or {}).get("capabilities") or {}
        self.notify("initialized", {})
        return result

    def did_open(self, repo, rel_path):
        full = os.path.join(repo, rel_path)
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            return
        ext = os.path.splitext(rel_path)[1].lower()
        self.notify("textDocument/didOpen", {"textDocument": {
            "uri": path_to_uri(full),
            "languageId": LANG_BY_EXT.get(ext, "plaintext"),
            "version": 1, "text": text}})

    def close(self, timeout=5):
        try:
            if self.proc.poll() is None:
                try:
                    self.request("shutdown", {}, timeout=timeout)
                    self.notify("exit", {})
                except LspError:
                    pass
                try:
                    self.proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    self.proc.terminate()
                    try:
                        self.proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        self.proc.kill()
        finally:
            for stream in (self.proc.stdin, self.proc.stdout,
                           self.proc.stderr):
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def path_to_uri(path):
    return Path(os.path.abspath(path)).as_uri()


def uri_to_rel(uri, repo):
    if not uri or not uri.startswith("file:"):
        return uri or ""
    path = urllib.request.url2pathname(urllib.parse.urlparse(uri).path)
    try:
        return os.path.relpath(path, repo)
    except ValueError:
        return path


# ------------------------------------------------------------ servidores
@dataclass
class ServerSpec:
    name: str          # "volar" | "kotlin"
    label: str
    cmd: list
    extensions: tuple
    initialization_options: dict = field(default_factory=dict)


def find_tsdk(repo, server_bin=None):
    """tsdk para Volar v2: el typescript del repo o el global."""
    candidates = []
    for env_name in ("REVISOR_TSDK", "VUE_TSDK"):
        if os.environ.get(env_name):
            candidates.append(os.environ[env_name])
    candidates.append(os.path.join(repo, "node_modules", "typescript", "lib"))
    if server_bin:
        real = os.path.realpath(server_bin)
        base = os.path.dirname(os.path.dirname(real))
        candidates += [
            os.path.join(base, "lib", "node_modules", "typescript", "lib"),
            os.path.join(base, "node_modules", "typescript", "lib"),
            os.path.join(os.path.dirname(real), "..", "typescript", "lib"),
        ]
    for cand in candidates:
        cand = os.path.normpath(cand)
        if os.path.exists(os.path.join(cand, "typescript.js")):
            return cand
    return None


def discover_servers(repo):
    """Servidores instalados (o forzados por env). Lista de ServerSpec."""
    specs = []
    vue_cmd = os.environ.get("REVISOR_LSP_VUE_CMD")
    vue_bin = shutil.which("vue-language-server")
    if vue_cmd or vue_bin:
        cmd = shlex.split(vue_cmd) if vue_cmd else [vue_bin, "--stdio"]
        tsdk = find_tsdk(repo, cmd[0] if cmd else None)
        # Volar v2 sin hybridMode: el propio servidor atiende TS/JS y
        # .vue (takeover); con hybridMode haria falta tsserver aparte.
        options = {"vue": {"hybridMode": False}}
        if tsdk:
            options["typescript"] = {"tsdk": tsdk}
        specs.append(ServerSpec("volar", "Volar v2 (Vue)", cmd,
                                VUE_EXTS, options))
    kt_cmd = os.environ.get("REVISOR_LSP_KOTLIN_CMD")
    kt_bin = shutil.which("kotlin-lsp") or shutil.which(
        "kotlin-language-server")
    if kt_cmd or kt_bin:
        if kt_cmd:
            cmd = shlex.split(kt_cmd)
        elif os.path.basename(kt_bin) == "kotlin-lsp":
            cmd = [kt_bin, "--stdio"]   # JetBrains kotlin-lsp
        else:
            cmd = [kt_bin]              # fwcd kotlin-language-server
        specs.append(ServerSpec("kotlin", "Kotlin LSP", cmd, KOTLIN_EXTS))
    return specs


# ------------------------------------------------------------ sitios
DECL_HINT = re.compile(
    r"\b(?:fun|function|class|object|interface|val|var|const|let|type|"
    r"enum|def)\b|=>|\bexport\b")


def repo_files(repo, extensions=SCAN_EXTS, cap=4000):
    """Archivos del repo (git ls-files si hay, si no walk podado)."""
    try:
        r = subprocess.run(["git", "-C", repo, "ls-files"],
                           capture_output=True, text=True, timeout=30)
        names = r.stdout.splitlines() if r.returncode == 0 else []
    except (OSError, subprocess.TimeoutExpired):
        names = []
    if not names:
        for base, dirs, files in os.walk(repo):
            dirs[:] = [d for d in dirs if d not in PRUNE_DIRS]
            for name in files:
                names.append(os.path.relpath(os.path.join(base, name), repo))
            if len(names) > cap:
                break
    return [n for n in names
            if os.path.splitext(n)[1].lower() in extensions][:cap]


def _read_lines(repo, rel_path, cap_bytes=2_000_000):
    try:
        with open(os.path.join(repo, rel_path), "rb") as fh:
            return fh.read(cap_bytes).decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def find_sites(repo, symbols, files, extensions):
    """Mejor sitio (declaracion si hay) de cada simbolo: {sym: (file,
    linea0, char0)}. Una sola pasada: primero archivos cambiados y
    luego el resto del repo con las extensiones del servidor."""
    changed = [f for f in (files or [])
               if os.path.splitext(f)[1].lower() in extensions]
    rest = [f for f in repo_files(repo, extensions) if f not in changed]
    words = {sym: re.compile(rf"\b{re.escape(sym)}\b") for sym in symbols}
    sites, fallback = {}, {}
    for rel in changed + rest:
        pending = [sym for sym in symbols if sym not in sites]
        if not pending:
            break
        for i, line in enumerate(_read_lines(repo, rel)):
            for sym in list(pending):
                m = words[sym].search(line)
                if not m:
                    continue
                if DECL_HINT.search(line):
                    sites[sym] = (rel, i, m.start())
                    pending.remove(sym)
                elif sym not in fallback and rel in changed:
                    fallback[sym] = (rel, i, m.start())
    for sym, site in fallback.items():
        sites.setdefault(sym, site)
    return sites


def heuristic_edges(graph, repo, symbols, max_per_symbol=8):
    """Aristas regex de baja confianza; base cuando no hay LSP."""
    words = {sym: re.compile(rf"\b{re.escape(sym)}\b") for sym in symbols}
    counts = {sym: 0 for sym in symbols}
    for rel in repo_files(repo):
        pending = [sym for sym in symbols if counts[sym] < max_per_symbol]
        if not pending:
            break
        for i, line in enumerate(_read_lines(repo, rel)):
            if DECL_HINT.search(line):
                continue
            for sym in pending:
                if counts[sym] < max_per_symbol and words[sym].search(line):
                    src = graph.site_node(rel, rel, i + 1)
                    graph.add_edge(src, graph.symbol_node(sym),
                                   "heuristic-reference", CONF_HEURISTIC,
                                   "heuristic:regex", rel, i + 1)
                    counts[sym] += 1
    return graph


# ------------------------------------------------------------ consulta
def _pos_params(repo, rel, line0, char0):
    return {"textDocument": {"uri": path_to_uri(os.path.join(repo, rel))},
            "position": {"line": line0, "character": char0}}


def _item_node(graph, repo, item):
    rel = uri_to_rel(item.get("uri", ""), repo)
    rng = item.get("selectionRange") or item.get("range") or {}
    line = (rng.get("start") or {}).get("line", 0) + 1
    name = item.get("name") or "?"
    return graph.add_node(f"sym:{name}@{rel}:{line}", name, rel, line), rel, line


def query_server(spec, repo, symbols, files, graph, deadline,
                 per_request=30):
    """Rellena el grafo con aristas exactas; devuelve notas.

    Cualquier fallo (timeout, crash, sin capacidad) degrada ese
    simbolo/servidor y se anota; nunca lanza.
    """
    notes = []
    sites = find_sites(repo, symbols, files, spec.extensions)
    if not sites:
        notes.append(f"{spec.label}: sin simbolos en "
                     f"{'/'.join(spec.extensions)}")
        return notes

    def budget(cap):
        return min(cap, deadline - time.monotonic())

    try:
        client = LspClient(spec.cmd, repo)
    except OSError as exc:
        notes.append(f"{spec.label}: no arranca ({exc}); degradado a "
                     "heuristica")
        return notes
    exact = 0
    try:
        try:
            client.initialize(repo, spec.initialization_options,
                              timeout=budget(60))
        except LspError as exc:
            notes.append(f"{spec.label}: initialize fallo ({exc}); "
                         "degradado a heuristica")
            return notes
        caps = client.capabilities
        for rel in sorted({s[0] for s in sites.values()}):
            try:
                client.did_open(repo, rel)
            except LspError:
                break
        for sym, (rel, line0, char0) in sites.items():
            if deadline - time.monotonic() <= 0:
                notes.append(f"{spec.label}: presupuesto agotado, "
                             "resto degradado a heuristica")
                break
            dst = graph.symbol_node(sym, rel, line0 + 1)
            done = False
            if caps.get("callHierarchyProvider"):
                try:
                    items = client.request(
                        "textDocument/prepareCallHierarchy",
                        _pos_params(repo, rel, line0, char0),
                        timeout=budget(per_request)) or []
                    for item in items[:2]:
                        self_node, _, _ = _item_node(graph, repo, item)
                        incoming = client.request(
                            "callHierarchy/incomingCalls", {"item": item},
                            timeout=budget(per_request)) or []
                        for call in incoming[:20]:
                            caller, crel, cline = _item_node(
                                graph, repo, call.get("from") or {})
                            ranges = call.get("fromRanges") or []
                            rline = ((ranges[0].get("start") or {})
                                     .get("line", cline - 1) + 1
                                     if ranges else cline)
                            graph.add_edge(caller, dst, "incoming-call",
                                           CONF_CALL_HIERARCHY,
                                           f"lsp:{spec.name}", crel, rline)
                            exact += 1
                        outgoing = client.request(
                            "callHierarchy/outgoingCalls", {"item": item},
                            timeout=budget(per_request)) or []
                        for call in outgoing[:20]:
                            callee, crel, cline = _item_node(
                                graph, repo, call.get("to") or {})
                            graph.add_edge(self_node, callee,
                                           "outgoing-call",
                                           CONF_CALL_HIERARCHY,
                                           f"lsp:{spec.name}", crel, cline)
                            exact += 1
                    done = bool(items)
                except LspError as exc:
                    notes.append(f"{spec.label}: call hierarchy de "
                                 f"`{sym}` degradado ({exc})")
            if not done and caps.get("referencesProvider"):
                try:
                    params = _pos_params(repo, rel, line0, char0)
                    params["context"] = {"includeDeclaration": False}
                    refs = client.request("textDocument/references", params,
                                          timeout=budget(per_request)) or []
                    for ref in refs[:20]:
                        rrel = uri_to_rel(ref.get("uri", ""), repo)
                        rline = ((ref.get("range") or {}).get("start")
                                 or {}).get("line", 0) + 1
                        if rrel == rel and rline == line0 + 1:
                            continue
                        src = graph.site_node(rrel, rrel, rline)
                        graph.add_edge(src, dst, "reference",
                                       CONF_REFERENCES, f"lsp:{spec.name}",
                                       rrel, rline)
                        exact += 1
                except LspError as exc:
                    notes.append(f"{spec.label}: references de `{sym}` "
                                 f"degradado ({exc})")
    finally:
        client.close(timeout=max(1.0, min(5.0, budget(5))))
    notes.append(f"{spec.label}: activo, {exact} aristas exactas LSP")
    return notes


def collect_graph(repo, symbols, files=None, total_timeout=None,
                  per_request=30, servers=None):
    """Grafo completo: LSP exacto donde se pueda + heuristica debajo.

    total_timeout: presupuesto total en segundos (env
    REVISOR_LSP_TIMEOUT / INPUT_LSP_TIMEOUT, defecto 120; 0 = sin LSP).
    Devuelve (Graph, notas). Nunca lanza.
    """
    symbols = list(dict.fromkeys(symbols))[:10]
    graph = Graph()
    notes = []
    if total_timeout is None:
        raw = (os.environ.get("REVISOR_LSP_TIMEOUT")
               or os.environ.get("INPUT_LSP_TIMEOUT") or "120")
        try:
            total_timeout = float(raw)
        except ValueError:
            total_timeout = 120.0
    if servers is None:
        servers = discover_servers(repo) if total_timeout > 0 else []
    if total_timeout <= 0:
        notes.append("LSP: desactivado (timeout 0), solo heuristica")
    elif not servers:
        notes.append("Volar/Kotlin LSP: no instalados (opcional, ver "
                     "docs/capas.md); grafo heuristico")
    else:
        # Solo servidores con archivos relevantes cambiados o en repo.
        relevant = []
        for spec in servers:
            changed = [f for f in (files or [])
                       if os.path.splitext(f)[1].lower() in spec.extensions]
            if changed or repo_files(repo, spec.extensions, cap=50):
                relevant.append(spec)
            else:
                notes.append(f"{spec.label}: sin archivos "
                             f"{'/'.join(spec.extensions)}, no arranca")
        deadline = time.monotonic() + total_timeout
        for i, spec in enumerate(relevant):
            # Reparto justo del presupuesto entre servidores restantes.
            share = deadline - (deadline - time.monotonic()) / max(
                1, len(relevant) - i) if i < len(relevant) - 1 else deadline
            try:
                notes += query_server(spec, repo, symbols, files, graph,
                                      share, per_request=per_request)
            except Exception as exc:  # degradar siempre, nunca bloquear
                notes.append(f"{spec.label}: error inesperado ({exc}); "
                             "degradado a heuristica")
    try:
        heuristic_edges(graph, repo, symbols)
    except Exception as exc:
        notes.append(f"heuristica: error ({exc})")
    return graph, notes
