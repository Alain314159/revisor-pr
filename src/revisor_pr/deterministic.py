"""Capas deterministas fase 1-2: secretos, OSV delta, reglas propias,
CodeQL SARIF opt-in. Todo degrada sin bloquear; nada sale a IA sin
redactar secretos primero."""
import json, os, re, shutil, subprocess, urllib.request

SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|secret|token|password|passwd|private[_-]?key)\b"
    r"(\s*[:=]\s*)[\"']?[A-Za-z0-9_\-./+]{8,}[\"']?|"
    r"\b(ghp|gho|github_pat|sk|AIza|xox[baprs])[-_][A-Za-z0-9_\-]{10,}\b|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----")

def redact(text):
    return SECRET_RE.sub(lambda m: (m.group(1) + m.group(2) + "[REDACTADO]")
                         if m.group(1) else "[REDACTADO]", text)

def _run(cmd, cwd, timeout=120):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                           timeout=timeout)
        return r.returncode, (r.stdout + r.stderr)[:6000]
    except Exception as e:
        return -1, str(e)[:300]

def gitleaks(repo):
    exe = shutil.which("gitleaks")
    if not exe:
        return ["gitleaks: no instalado (la Action lo instala)"], []
    rc, out = _run([exe, "detect", "--no-git", "--redact",
                    "--report-format", "json", "--report-path", "-"], repo)
    findings = []
    try:
        for f in json.loads(out[out.index("["):]) if "[" in out else []:
            findings.append({"file": f.get("File", ""), "line": f.get("StartLine", 1),
                             "severity": "P1", "title": "Secreto detectado (gitleaks)",
                             "scenario": f.get("Description", "credencial en el repo"),
                             "evidence": f.get("RuleID", ""), "confidence": 0.97,
                             "sources": ["gitleaks"], "verdict": "confirmed"})
    except Exception:
        pass
    return [f"gitleaks: {len(findings)} secreto(s)"], findings

DEP_FILES = {"package.json": "npm", "requirements.txt": "PyPI",
             "pyproject.toml": "PyPI", "go.mod": "Go", "Cargo.toml": "crates.io",
             "Gemfile.lock": "RubyGems", "composer.json": "Packagist"}

def osv_delta(repo, files):
    """Solo dependencias tocadas en el diff, vía OSV API pública."""
    touched = [f for f in files if os.path.basename(f) in DEP_FILES]
    if not touched:
        return ["OSV: sin manifiestos tocados"], []
    notes, findings = [], []
    for f in touched[:3]:
        try:
            text = open(os.path.join(repo, f), encoding="utf-8",
                        errors="ignore").read()
        except OSError:
            continue
        pkgs = re.findall(r'"([@\w./-]+)"\s*:\s*"[\^~>=< ]*([\d][\w.-]*)"', text)
        pkgs += re.findall(r'^([A-Za-z0-9_.-]+)==([\d][\w.-]*)', text, re.M)
        for name, ver in pkgs[:20]:
            try:
                req = urllib.request.Request(
                    "https://api.osv.dev/v1/query",
                    data=json.dumps({"package": {"name": name, "ecosystem":
                        DEP_FILES[os.path.basename(f)]}, "version": ver}).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    vulns = json.load(r).get("vulns", [])
            except Exception:
                vulns = []
            for v in vulns[:3]:
                findings.append({"file": f, "line": 1, "severity": "P2",
                    "title": f"Dependencia vulnerable {name} {ver}",
                    "scenario": (v.get("summary") or v.get("id", ""))[:300],
                    "evidence": v.get("id", ""), "confidence": 0.9,
                    "sources": ["osv"], "verdict": "confirmed"})
    notes.append(f"OSV delta: {len(findings)} vulnerabilidad(es)")
    return notes, findings

OWN_RULES = [  # ast-grep/semgrep reglas propias, sin packs de terceros
    ("eval($$$)", "eval dinamico"), ("exec($$$)", "exec dinamico"),
    ("pickle.loads($$$)", "deserializacion insegura"),
    ("yaml.load($$$)", "yaml.load sin SafeLoader"),
    ("os.system($$$)", "shell via os.system"),
    ("subprocess.run($$$, shell=True)", "subprocess shell=True"),
]

def own_rules(repo, files):
    exe = shutil.which("ast-grep") or shutil.which("sg")
    if not exe:
        return ["ast-grep reglas propias: no instalado"], []
    findings = []
    for pat, label in OWN_RULES:
        rc, out = _run([exe, "run", "-p", pat, "--json=compact"], repo, 60)
        try:
            for m in json.loads(out) if out.strip().startswith("[") else []:
                f = m.get("file", "")
                if f not in files:
                    continue
                findings.append({"file": f,
                    "line": (m.get("range", {}).get("start", {}).get("line", 0) + 1),
                    "severity": "P2", "title": label,
                    "scenario": "patron peligroso en el diff (regla propia)",
                    "evidence": pat, "confidence": 0.8,
                    "sources": ["ast-grep"], "verdict": "uncertain"})
        except Exception:
            pass
    return [f"ast-grep reglas propias: {len(findings)}"], findings

def semgrep_own(repo, files):
    exe = shutil.which("semgrep")
    rules = os.path.join(repo, ".revisor-pr", "semgrep.yml")
    if not exe or not os.path.exists(rules):
        return ["Semgrep: solo reglas propias (.revisor-pr/semgrep.yml), ausente"], []
    rc, out = _run([exe, "--config", rules, "--json", "--quiet"] +
                   [f for f in files if os.path.exists(os.path.join(repo, f))],
                   repo, 180)
    findings = []
    try:
        for r in json.loads(out[out.index("{"):]).get("results", []):
            findings.append({"file": r.get("path", ""),
                "line": r.get("start", {}).get("line", 1), "severity": "P2",
                "title": r.get("check_id", "semgrep"),
                "scenario": (r.get("extra", {}).get("message") or "")[:300],
                "evidence": "semgrep regla propia", "confidence": 0.85,
                "sources": ["semgrep"], "verdict": "uncertain"})
    except Exception:
        pass
    return [f"Semgrep reglas propias: {len(findings)}"], findings

def codeql_sarif(repo):
    """Opt-in: si el workflow deja codeql.sarif, se ingiere. Nunca se
    ejecuta CodeQL aqui (licencia: gratis solo repos publicos)."""
    path = os.path.join(repo, "codeql.sarif")
    if not os.path.exists(path):
        return ["CodeQL: opt-in, sin codeql.sarif"], []
    findings = []
    try:
        data = json.load(open(path, encoding="utf-8"))
        for run in data.get("runs", []):
            for r in run.get("results", [])[:20]:
                loc = (r.get("locations") or [{}])[0].get("physicalLocation", {})
                findings.append({
                    "file": loc.get("artifactLocation", {}).get("uri", ""),
                    "line": loc.get("region", {}).get("startLine", 1),
                    "severity": "P2", "title": r.get("ruleId", "codeql"),
                    "scenario": (r.get("message", {}).get("text") or "")[:300],
                    "evidence": "CodeQL SARIF", "confidence": 0.9,
                    "sources": ["codeql"], "verdict": "uncertain"})
    except Exception:
        pass
    return [f"CodeQL SARIF: {len(findings)}"], findings

def collect(repo, files):
    notes, findings = [], []
    for fn, args in ((gitleaks, (repo,)), (osv_delta, (repo, files)),
                     (own_rules, (repo, files)),
                     (semgrep_own, (repo, files)), (codeql_sarif, (repo,))):
        try:
            n, f = fn(*args)
        except Exception as e:
            n, f = [f"{fn.__name__}: error {str(e)[:80]}"], []
        notes += n; findings += f
    return notes, findings
