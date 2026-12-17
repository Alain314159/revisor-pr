"""Servidor LSP falso para tests: JSON-RPC con framing real.

Modos por env FAKE_LSP_MODE:
- normal: call hierarchy + references; durante initialize pide
  workspace/configuration al cliente y espera su respuesta.
- no-call-hierarchy: solo references.
- slow: prepare/references duermen 5 s (para timeouts).
- crash: muere al recibir initialize.
Si FAKE_LSP_LOG esta puesto, anota cada metodo y los
initializationOptions recibidos en ese archivo (JSON por linea).
"""
import json
import os
import sys
import time


def send(payload):
    body = json.dumps(payload).encode()
    sys.stdout.buffer.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
    sys.stdout.buffer.flush()


def read():
    headers = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        if not line.strip():
            break
        if b":" in line:
            k, v = line.split(b":", 1)
            headers[k.strip().lower()] = v.strip()
    body = sys.stdin.buffer.read(int(headers[b"content-length"]))
    return json.loads(body)


def log(entry):
    path = os.environ.get("FAKE_LSP_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")


def item(name, uri, line):
    rng = {"start": {"line": line, "character": 0},
           "end": {"line": line, "character": len(name)}}
    return {"name": name, "kind": 12, "uri": uri, "range": rng,
            "selectionRange": rng}


def main():
    mode = os.environ.get("FAKE_LSP_MODE", "normal")
    while True:
        msg = read()
        if msg is None:
            return
        method = msg.get("method")
        if method is None:
            continue  # respuesta del cliente a nuestra peticion
        log({"method": method,
             "initializationOptions": (msg.get("params") or {}).get(
                 "initializationOptions")})
        if method == "exit":
            return
        if "id" not in msg:
            continue
        params = msg.get("params") or {}
        if method == "initialize":
            if mode == "crash":
                return
            # Peticion servidor -> cliente: el cliente debe responder.
            send({"jsonrpc": "2.0", "id": 900,
                  "method": "workspace/configuration",
                  "params": {"items": [{"section": "vue"}]}})
            reply = read()
            log({"config_reply": reply})
            caps = {"referencesProvider": True}
            if mode != "no-call-hierarchy":
                caps["callHierarchyProvider"] = True
            send({"jsonrpc": "2.0", "id": msg["id"],
                  "result": {"capabilities": caps}})
        elif method == "shutdown":
            send({"jsonrpc": "2.0", "id": msg["id"], "result": None})
        elif method == "textDocument/prepareCallHierarchy":
            if mode == "slow":
                time.sleep(5)
            uri = params["textDocument"]["uri"]
            line = params["position"]["line"]
            send({"jsonrpc": "2.0", "id": msg["id"],
                  "result": [item("suma", uri, line)]})
        elif method == "callHierarchy/incomingCalls":
            uri = params["item"]["uri"]
            caller_uri = uri.rsplit("/", 1)[0] + "/caller.vue"
            send({"jsonrpc": "2.0", "id": msg["id"], "result": [{
                "from": item("usaSuma", caller_uri, 3),
                "fromRanges": [{"start": {"line": 4, "character": 2},
                                "end": {"line": 4, "character": 6}}]}]})
        elif method == "callHierarchy/outgoingCalls":
            uri = params["item"]["uri"]
            send({"jsonrpc": "2.0", "id": msg["id"], "result": [{
                "to": item("helper", uri, 9),
                "fromRanges": [{"start": {"line": 1, "character": 2},
                                "end": {"line": 1, "character": 8}}]}]})
        elif method == "textDocument/references":
            if mode == "slow":
                time.sleep(5)
            uri = params["textDocument"]["uri"]
            ref_uri = uri.rsplit("/", 1)[0] + "/caller.vue"
            send({"jsonrpc": "2.0", "id": msg["id"], "result": [
                {"uri": ref_uri,
                 "range": {"start": {"line": 4, "character": 2},
                           "end": {"line": 4, "character": 6}}} ]})
        else:
            send({"jsonrpc": "2.0", "id": msg["id"], "result": None})


if __name__ == "__main__":
    main()
