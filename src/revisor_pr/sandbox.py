"""Ejecucion de tests afectados en sandbox, como evidencia ejecutable.

Detecta el comando de tests del repo (Python, Node, Go, Rust, Gradle,
Maven), lo acota a los tests afectados por los archivos cambiados y lo
corre con timeout, sin secretos en el entorno, HOME temporal, flags
offline de cada ecosistema y, si esta disponible, namespace de red
aislado (unshare -rn): sin red extra. El resultado se adjunta a los
hallazgos: un test afectado que falla es evidencia que sube la
confianza; que pase NO refuta un escenario que el test no cubre, solo
deprioriza hallazgos de confianza muy baja. Fallos de infraestructura
(dependencia ausente, error de coleccion, timeout) son inconclusos y
no mueven la confianza: filtro de precision.

Ejecutar codigo del repo revisado es inherente a correr sus tests; por
eso el entorno va depurado (ningun *_API_KEY/*_TOKEN/secreto pasa) y
se recomienda checkout con persist-credentials: false.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time

SKIP_DIRS = {".git", "node_modules", "build", "dist", "target",
             ".venv", "venv", "__pycache__", ".gradle", "vendor"}
TEST_RE = re.compile(
    r"(^|/)(test_[^/]+|[^/]+_test|[^/]+Test|[^/]+Tests|[^/]+Spec|"
    r"[^/]+_spec)\.(py|js|jsx|ts|tsx|mjs|cjs|go|kt|java|rb)$"
    r"|(^|/)[^/]+\.(test|spec)\.(js|jsx|ts|tsx|mjs|cjs)$"
    r"|(^|/)tests?/[^/]+\.(py|js|jsx|ts|tsx|mjs|cjs)$")
INFRA_RE = re.compile(
    r"ModuleNotFoundError|ImportError|No module named|Cannot find module|"
    r"ERR_MODULE_NOT_FOUND|command not found|Could not resolve|"
    r"Failed to download|Could not download|Network is unreachable|"
    r"Name or service not known|getaddrinfo|ECONNREFUSED|"
    r"error: no such command|not found in|BUILD FAILED.*(resolve|download)|"
    r"collection error|errors during collection", re.I)
SECRET_RE = re.compile(r"(API_KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|"
                       r"PRIVATE_KEY|AUTH)", re.I)
KEEP_ENV = ("PATH", "LANG", "LC_ALL", "TZ", "SYSTEMROOT", "JAVA_HOME",
            "ANDROID_HOME", "ANDROID_SDK_ROOT", "NODE_PATH")


def list_files(repo):
    try:
        r = subprocess.run(["git", "-C", repo, "ls-files"],
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.splitlines()[:20000]
    except Exception:
        pass
    out = []
    for root, dirs, names in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for n in names:
            out.append(os.path.relpath(os.path.join(root, n), repo))
            if len(out) >= 20000:
                return out
    return out


def _stem(path):
    base = os.path.basename(path)
    stem = re.sub(r"\.(test|spec)\.[^.]+$|\.[^.]+$", "", base)
    return re.sub(r"^(test_|Test)|(_test|Test|Tests|Spec|_spec)$", "", stem)


def _is_test(path):
    return bool(TEST_RE.search(path))


def affected_tests(repo, changed, all_files):
    """{archivo cambiado: [tests afectados]} por nombre o mencion."""
    tests = [f for f in all_files if _is_test(f)]
    contents = {}
    for t in tests[:2000]:
        try:
            with open(os.path.join(repo, t), encoding="utf-8",
                      errors="replace") as fh:
                contents[t] = fh.read(262144)
        except OSError:
            contents[t] = ""
    mapping = {}
    for src in changed:
        if _is_test(src):
            mapping[src] = [src] if src in all_files else []
            continue
        stem = _stem(src)
        hits = []
        # Stem corto: solo coincidencia exacta de nombre, sin buscar
        # la palabra en contenidos (demasiados falsos positivos).
        word = (re.compile(r"\b" + re.escape(stem) + r"\b")
                if len(stem) >= 3 else None)
        for t in tests:
            if _stem(t).lower() == stem.lower() or (
                    word and word.search(contents.get(t, ""))):
                hits.append(t)
        if hits:
            mapping[src] = sorted(set(hits))
    return mapping


def _read(repo, name):
    try:
        with open(os.path.join(repo, name), encoding="utf-8",
                  errors="replace") as fh:
            return fh.read(262144)
    except OSError:
        return ""


def _plan(name, argv, tests, sources, reason):
    return {"name": name, "argv": argv, "test_files": sorted(set(tests)),
            "sources": sorted(set(sources)), "reason": reason}


def detect_plans(repo, changed):
    """Planes de test acotados a lo afectado. (planes, notas)"""
    all_files = list_files(repo)
    mapping = affected_tests(repo, changed, all_files)
    by_ext = {}
    for src, tests in mapping.items():
        for t in tests:
            by_ext.setdefault(os.path.splitext(t)[1], []).append((src, t))
    changed_set = set(changed)
    plans, notes = [], []

    def sources_for(exts):
        pairs = [p for e in exts for p in by_ext.get(e, [])]
        return [s for s, _ in pairs], [t for _, t in pairs]

    # Python: pytest si hay config/deps, si no unittest por modulo.
    srcs, tests = sources_for([".py"])
    py_config = changed_set & {"pyproject.toml", "setup.cfg", "pytest.ini",
                               "requirements.txt", "setup.py"}
    if tests or (py_config and any(f.endswith(".py") for f in all_files
                                   if _is_test(f))):
        cfg = "".join(_read(repo, f) for f in
                      ("pyproject.toml", "setup.cfg", "pytest.ini",
                       "requirements.txt", "requirements-dev.txt"))
        if "pytest" in cfg:
            argv = ["python3", "-m", "pytest", "-q",
                    "-p", "no:cacheprovider"] + (sorted(set(tests))
                                                 or ["tests"])
            plans.append(_plan("pytest", argv, tests, srcs,
                               "tests python afectados"))
        elif tests:
            mods = []
            for t in sorted(set(tests)):
                mod = t[:-3].replace("/", ".")
                if mod.startswith("src."):
                    mod = mod[4:]
                if "." in mod and not os.path.exists(os.path.join(
                        repo, os.path.dirname(t), "__init__.py")):
                    mod = mod.rsplit(".", 1)[-1]
                mods.append(mod)
            plans.append(_plan("unittest",
                               ["python3", "-m", "unittest"] + mods,
                               tests, srcs, "tests python afectados"))

    # Node: solo runners filtrables por archivo; script opaco no se corre
    # entero (violaria "solo afectados"), se anota.
    srcs, tests = sources_for([".js", ".jsx", ".ts", ".tsx", ".mjs",
                                ".cjs"])
    pkg_txt = _read(repo, "package.json")
    if pkg_txt and (tests or "package.json" in changed_set):
        try:
            pkg = json.loads(pkg_txt)
        except ValueError:
            pkg = {}
        deps = {**pkg.get("dependencies", {}),
                 **pkg.get("devDependencies", {})}
        script = (pkg.get("scripts") or {}).get("test", "")
        runner = next((r for r in ("vitest", "jest", "mocha")
                       if r in deps or r in script), None)
        if runner and tests:
            local = os.path.join(repo, "node_modules", ".bin", runner)
            exe = ["./node_modules/.bin/" + runner] if os.path.exists(
                local) else ["npx", "--no-install", runner]
            extra = ["run"] if runner == "vitest" else []
            plans.append(_plan(runner, exe + extra + sorted(set(tests)),
                               tests, srcs, "tests node afectados"))
        elif "node --test" in script and tests:
            plans.append(_plan("node --test",
                               ["node", "--test"] + sorted(set(tests)),
                               tests, srcs, "tests node afectados"))
        elif tests or script:
            notes.append("node: script de test no filtrable por archivo; "
                         "no se corre la suite entera")

    # Go: paquetes de los .go cambiados / tests afectados.
    go_dirs = sorted({os.path.dirname(f) or "."
                      for f in changed if f.endswith(".go")} |
                     {os.path.dirname(t) or "."
                      for _, t in by_ext.get(".go", [])})
    if go_dirs and os.path.exists(os.path.join(repo, "go.mod")):
        pkgs = ["./" if d == "." else "./" + d + "/" for d in go_dirs]
        plans.append(_plan("go test", ["go", "test"] + pkgs,
                           [t for _, t in by_ext.get(".go", [])],
                           [f for f in changed if f.endswith(".go")],
                           "paquetes go afectados"))

    # Rust: integracion por --test <stem>; unitarios exigen crate entero.
    rs_changed = [f for f in changed if f.endswith(".rs")]
    if rs_changed and os.path.exists(os.path.join(repo, "Cargo.toml")):
        integ = sorted({_stem(f) for f in rs_changed
                        if f.startswith("tests/")})
        argv = ["cargo", "test", "--offline"]
        for stem in integ:
            argv += ["--test", stem]
        plans.append(_plan("cargo test", argv,
                           [f for f in rs_changed if _is_test(f)],
                           rs_changed,
                           "crate rust afectado (no acotable por archivo)"
                           if not integ else "tests de integracion"))

    # Gradle / Maven: clases *Test de los simbolos tocados.
    jvm_srcs, jvm_tests = sources_for([".kt", ".java"])
    classes = sorted({os.path.splitext(os.path.basename(t))[0]
                      for t in jvm_tests})
    if classes and os.path.exists(os.path.join(repo, "gradlew")):
        argv = ["./gradlew", "test", "--offline", "--console=plain"]
        for c in classes:
            argv += ["--tests", "*" + c]
        plans.append(_plan("gradle test", argv, jvm_tests, jvm_srcs,
                           "clases de test JVM afectadas"))
    elif classes and os.path.exists(os.path.join(repo, "pom.xml")):
        plans.append(_plan("maven test",
                           ["mvn", "-o", "-q", "test",
                            "-Dtest=" + ",".join(classes)],
                           jvm_tests, jvm_srcs,
                           "clases de test JVM afectadas"))
    elif jvm_tests:
        notes.append("jvm: sin gradlew ni pom.xml; tests no ejecutados")

    if not plans and not notes:
        notes.append("sin tests afectados detectables para el diff")
    return plans, notes


def sandbox_env(repo, home):
    env = {k: os.environ[k] for k in KEEP_ENV
           if k in os.environ and not SECRET_RE.search(k)}
    env.update({
        "HOME": home, "TMPDIR": home, "CI": "true",
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
        "PYTHONPATH": os.pathsep.join(
            [os.path.join(repo, "src"), repo,
             os.path.join(repo, "tests")]),
        "PIP_NO_INDEX": "1", "npm_config_offline": "true",
        "npm_config_cache": os.path.join(home, ".npm"),
        "GOPROXY": "off", "GOFLAGS": "-mod=mod",
        "GOCACHE": os.path.join(home, ".gocache"),
        "GOPATH": os.path.join(home, "go"),
        "CARGO_NET_OFFLINE": "true",
        "GRADLE_USER_HOME": os.path.join(home, ".gradle"),
        "MAVEN_OPTS": "-Dmaven.repo.local=" + os.path.join(home, ".m2"),
    })
    return env


def _limits(timeout):
    def apply():
        try:
            import resource
            resource.setrlimit(resource.RLIMIT_CPU,
                               (timeout + 10, timeout + 20))
            resource.setrlimit(resource.RLIMIT_FSIZE,
                               (256 * 1024 * 1024,) * 2)
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        except Exception:
            pass
    return apply


def classify(plan_name, exit_code, output, timed_out):
    if timed_out:
        return "inconclusive"
    if exit_code == 0:
        return "passed"
    if plan_name == "pytest" and exit_code != 1:
        return "inconclusive"  # 2 coleccion, 3 interno, 4 uso, 5 sin tests
    if INFRA_RE.search(output or ""):
        return "inconclusive"
    return "failed"


def run_plan(repo, plan, timeout):
    """Corre un plan en sandbox. Nunca lanza; devuelve evidencia."""
    start = time.time()
    isolated = False
    if shutil.which("unshare"):
        try:
            isolated = subprocess.run(["unshare", "-rn", "--", "true"],
                capture_output=True, timeout=5).returncode == 0
        except Exception:
            isolated = False
    argv = (["unshare", "-rn", "--"] if isolated else []) + plan["argv"]
    with tempfile.TemporaryDirectory(prefix="revisor-pr-") as home:
        try:
            proc = subprocess.Popen(
                argv, cwd=repo, env=sandbox_env(repo, home),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, start_new_session=True,
                preexec_fn=_limits(timeout))
        except OSError as e:
            return {**plan, "status": "inconclusive", "exit": None,
                    "segundos": 0.0, "red_aislada": isolated,
                    "salida": f"no se pudo lanzar: {e}"[:500]}
        timed_out = False
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            out, _ = proc.communicate()
    out = (out or "")[-4000:]
    return {**plan, "status": classify(plan["name"], proc.returncode,
                                       out, timed_out),
            "exit": proc.returncode, "timeout": timed_out,
            "segundos": round(time.time() - start, 1),
            "red_aislada": isolated, "salida": out}


def run_affected(repo, changed, timeout=300):
    """Evidencia ejecutable de los tests afectados por el diff."""
    plans, notes = detect_plans(repo, changed)
    results, deadline = [], time.time() + max(10, timeout)
    for plan in plans:
        left = int(deadline - time.time())
        if left <= 0:
            notes.append(f"{plan['name']}: sin presupuesto de tiempo")
            results.append({**plan, "status": "inconclusive",
                            "exit": None, "segundos": 0.0,
                            "red_aislada": False,
                            "salida": "timeout global agotado"})
            continue
        results.append(run_plan(repo, plan, left))
    return {"planes": results, "notas": notes,
            "resumen": {s: sum(1 for r in results if r["status"] == s)
                        for s in ("passed", "failed", "inconclusive")}}


def evidence_section(evidence):
    """Texto para el paquete de revision (antes de que la IA revise)."""
    if not evidence or not evidence["planes"]:
        notas = "; ".join(evidence["notas"]) if evidence else ""
        return ("## Evidencia ejecutable (tests afectados)\n"
                f"No se corrieron tests: {notas or 'sin planes'}.\n")
    lines = ["## Evidencia ejecutable (tests afectados, sandbox sin red)",
             "Un fallo aqui es evidencia real contra el cambio; que "
             "pasen NO descarta bordes que los tests no cubren. "
             "Inconcluso = infraestructura, no cuenta ni a favor ni "
             "en contra."]
    for r in evidence["planes"]:
        lines.append(f"\n### {r['name']}: {r['status']} "
                     f"(exit {r['exit']}, {r['segundos']}s, "
                     f"{' '.join(r['argv'])})")
        if r["salida"].strip():
            lines.append("```\n" + r["salida"][-2500:] + "\n```")
    return "\n".join(lines) + "\n"


def attach_evidence(findings, evidence):
    """Adjunta evidencia a hallazgos y ajusta confianza (precision).

    Fallo en test afectado que cubre el archivo del hallazgo: +0.2.
    Pase: -0.05 y deprioriza solo si la confianza ya era muy baja.
    Inconcluso o sin cobertura: sin cambio. Nunca rechaza un hallazgo.
    """
    if not evidence:
        return findings
    for f in findings:
        base = os.path.basename(str(f.get("file", "")))
        covering = [r for r in evidence["planes"]
                    if str(f.get("file", "")) in r["sources"]
                    or base in {os.path.basename(s) for s in r["sources"]}
                    or str(f.get("file", "")) in r["test_files"]]
        if not covering:
            f["exec"] = "not_run"
            continue
        failed = [r for r in covering if r["status"] == "failed"]
        passed = [r for r in covering if r["status"] == "passed"]
        if failed:
            r = failed[0]
            lines = [ln for ln in r["salida"].splitlines()
                     if base in ln or _stem(base) in ln]
            f["exec"] = "failed"
            f["exec_evidence"] = {
                "comando": " ".join(r["argv"]), "exit": r["exit"],
                "tests": r["test_files"],
                "salida": "\n".join(lines[-5:]) or r["salida"][-800:]}
            f["confidence"] = round(min(0.99, f["confidence"] + 0.2), 3)
        elif passed:
            f["exec"] = "passed"
            f["exec_evidence"] = {
                "comando": " ".join(passed[0]["argv"]),
                "tests": passed[0]["test_files"]}
            f["confidence"] = round(max(0.05, f["confidence"] - 0.05), 3)
            if f["confidence"] < 0.35:
                f["exec_filter"] = "deprioritized"
        else:
            f["exec"] = "inconclusive"
    return findings
