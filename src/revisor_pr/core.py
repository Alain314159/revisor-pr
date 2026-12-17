"""Nucleo de revisor-pr: paquete de contexto y hallazgos falsables."""
import json, os, re, subprocess

CHECKLIST = """CHECKLIST DE BORDES OBLIGATORIO (revisa cada punto contra el diff):
1. Recreacion de actividad / muerte de proceso / rotacion / cambio de
   tema o idioma mientras un selector, dialogo o flujo externo esta
   abierto: ¿el estado pendiente sobrevive (rememberSaveable, archivo,
   ViewModel) o vive solo en remember/callback temporal y se pierde?
2. Ventana baja, landscape, pantalla dividida y fuente grande
   (fontScale): ¿todo lo accionable sigue alcanzable y visible?
   ¿alturas fijas en dp que la etiqueta escalada puede exprimir?
   ¿dialogos sin scroll con botones fuera de pantalla?
3. Caminos alternos que saltan la logica nueva: shuffle, regenerar,
   cache, busqueda, export, atajos, otra pantalla que lee la misma
   fuente sin aplicar el filtro/regla que el diff introduce.
4. Estado ya mostrado: si el dato cambia tras mostrarse (toggle,
   exclusion, edicion), ¿la UI/lista ya visible se actualiza o queda
   vieja hasta recargar? ¿regenerar con conjunto vacio limpia lo viejo?
5. Entradas vacias/incompletas/invalidas: campo en blanco, hex corto,
   nulo, lista vacia, cero, duplicados: ¿se acepta en silencio un
   valor anterior o por defecto incorrecto?
6. Valores centinela de plataforma/datos reales: "<unknown>",
   "unknown", -1, 0, cadena vacia, fechas epoch: ¿el filtro cubre
   todas las formas que la fuente realmente produce?
7. Tipos y formatos: MIME real vs comodin, extension vs contenido,
   codificacion, unidades (dp/sp/px, s/ms), redondeos.
8. Tests del diff: ¿afirman el comportamiento (scroll llega, filtro
   excluye, persiste) o solo que renderiza/no explota? ¿cubren la
   fuente de datos nueva o solo el helper puro?
9. Concurrencia y orden: callbacks tardios, doble toque, emisiones
   iniciales que pisan estado guardado, escrituras fuera de orden.
10. Errores y permisos: denegado, sin red/disco, archivo ausente:
    ¿falla cerrado y avisa, o deja documento/estado vacio en silencio?
"""

DECL_RE = re.compile(
    r"^\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:public\s+|private\s+|internal\s+|"
    r"protected\s+|suspend\s+|inline\s+|override\s+|abstract\s+|open\s+|"
    r"final\s+|data\s+|sealed\s+|enum\s+|value\s+)*"
    r"(fun|class|object|interface|val|var|def|function)\s+"
    r"(?:<[^>]+>\s*)?([A-Za-z_][\w]*)")
SYMBOL_RE = re.compile(
    r"\b(?:fun|class|object|interface|val|var|def|function)\s+"
    r"(?:<[^>]+>\s*)?([A-Za-z_][\w]{2,})")


def git(repo, *args, timeout=120):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True,
                       text=True, timeout=timeout)
    if r.returncode != 0:
        raise SystemExit(f"git {' '.join(args[:3])} fallo: "
                         f"{(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def changed_files(repo, base, head):
    out = git(repo, "diff", "--name-status", f"{base}...{head}")
    files = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            files.append(parts[-1])
    return files


def added_lines(repo, base, head):
    """{archivo: [lineas anadidas en head]} desde el diff unificado."""
    diff = git(repo, "diff", "-U0", f"{base}...{head}")
    result, cur, new_line = {}, None, None
    for line in diff.splitlines():
        if line.startswith("diff --git"):
            cur, new_line = None, None
        elif line.startswith("+++ b/"):
            cur = line[6:]
            result.setdefault(cur, [])
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            new_line = int(m.group(1)) if m else None
        elif cur is not None and new_line is not None:
            if line.startswith("+") and not line.startswith("+++"):
                result[cur].append(new_line)
                new_line += 1
            elif line.startswith("-") and not line.startswith("---"):
                pass
            elif not line.startswith("\\"):
                new_line += 1
    return {k: v for k, v in result.items() if v}


def file_at(repo, head, path):
    r = subprocess.run(["git", "-C", repo, "show", f"{head}:{path}"],
                       capture_output=True, text=True, timeout=60)
    return r.stdout if r.returncode == 0 else ""


def brace_span(lines, start):
    """Fin (exclusivo) del bloque que abre en/desde start, por llaves."""
    depth, opened = 0, False
    for i in range(start, min(len(lines), start + 400)):
        code = re.sub(r'"(?:\\.|[^"\\])*"', '""', lines[i])
        code = code.split("//")[0]
        depth += code.count("{") - code.count("}")
        if "{" in code:
            opened = True
        if opened and depth <= 0:
            return i + 1
    return min(len(lines), start + 120)


def enclosing_units(text, changed, max_units=4, max_lines=110):
    """Unidad envolvente (funcion/clase) de cada linea cambiada."""
    lines = text.splitlines()
    decls = []
    for i, line in enumerate(lines):
        m = DECL_RE.match(line)
        if m:
            # Anotaciones justo encima pertenecen a la unidad.
            start = i
            while start > 0 and lines[start - 1].strip().startswith("@"):
                start -= 1
            decls.append((start, m.group(2), m.group(1)))
    spans = []
    for line_no in changed:
        idx = line_no - 1
        cand = [d for d in decls if d[0] <= idx]
        # La unidad es la funcion/clase envolvente, no un val interior.
        big = [d for d in cand if d[2] in
               ("fun", "class", "object", "interface", "def", "function")]
        cand = big or cand
        chosen = None
        for d in reversed(cand):
            end_try = brace_span(lines, d[0])
            if end_try > idx:
                chosen = (d[0], end_try, d[1])
                break
        if chosen:
            start, end, name = chosen
        elif cand:
            start, end, name = max(0, idx - 25), min(len(lines),
                                                     idx + 40), "?"
        else:
            start, end, name = max(0, idx - 25), min(len(lines),
                                                     idx + 40), "?"
        if end - start > max_lines:  # recortar alrededor del cambio
            start = max(start, idx - 60)
            end = min(end, idx + 100)
        if (start, end) not in [(s, e) for s, e, _ in spans]:
            spans.append((start, end, name))
        if len(spans) >= max_units:
            break
    out = []
    for start, end, name in spans:
        body = "\n".join(f"{i + 1}: {lines[i]}"
                         for i in range(start, end))
        out.append(f"--- unidad `{name}` lineas {start + 1}-{end}\n{body}")
    return "\n".join(out)


def callers(repo, head, symbols, changed, max_per=4, max_symbols=10):
    """Llamadores a 1 salto: git grep del simbolo en head."""
    parts = []
    for sym in list(symbols)[:max_symbols]:
        r = subprocess.run(
            ["git", "-C", repo, "grep", "-n", "-w", "-I", sym, head,
             "--", "*.kt", "*.java", "*.py", "*.ts", "*.tsx", "*.js"],
            capture_output=True, text=True, timeout=60)
        hits = []
        for line in r.stdout.splitlines():
            m = re.match(r"^[^:]+:([^:]+):(\d+):(.*)$", line)
            if not m:
                continue
            path, num, code = m.group(1), int(m.group(2)), m.group(3)
            if DECL_RE.match(code) and sym in code:
                continue  # la propia definicion
            hits.append(f"{path}:{num}: {code.strip()[:160]}")
            if len(hits) >= max_per:
                break
        if hits:
            parts.append(f"### `{sym}`\n" + "\n".join(hits))
    return "\n".join(parts)


def _summarize_test_diffs(diff):
    """Diffs de test resumidos: ocupan la mitad y diluyen el paquete."""
    parts = re.split(r"(?m)^(?=diff --git )", diff)
    out = []
    for part in parts:
        m = re.match(r"diff --git a/(\S+) b/(\S+)", part)
        if m and re.search(r"(Test|Tests)\.(kt|java|py|ts|tsx|js)$|/tests?/", m.group(2)):
            names = re.findall(r"^\+.*(?:fun|def|it\(|test\()\s*`?([A-Za-z_]\w*)", part, re.M)
            out.append(f"diff --git a/{m.group(1)} b/{m.group(2)}\n"
                       f"[diff de test resumido; tests: {', '.join(names[:20])}]\n")
        else:
            out.append(part)
    return "".join(out)

def build_package(repo, base, head, budget):
    diff = _summarize_test_diffs(git(repo, "diff", f"{base}...{head}"))
    files = changed_files(repo, base, head)
    added = added_lines(repo, base, head)
    symbols = []
    for line in diff.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            for sym in SYMBOL_RE.findall(line):
                if sym not in symbols:
                    symbols.append(sym)
    units = []
    for path in files:
        if path in added and re.search(r"\.(kt|java|py|ts|tsx|js)$", path):
            text = file_at(repo, head, path)
            if text:
                units.append(f"## {path}\n" +
                             enclosing_units(text, added[path]))
    head_pkg = (f"# Paquete de revision pre-PR\nbase={base} head={head}\n"
                f"archivos: {', '.join(files)}\n\n## {CHECKLIST}\n"
                f"## Diff\n```diff\n{diff}\n```\n\n")
    # Diff y checklist nunca se recortan; el contexto comparte el resto.
    room = max(4000, budget - len(head_pkg) - len(CHECKLIST) - 200)
    units_txt = "\n\n".join(units)
    callers_txt = callers(repo, head, symbols, files) or "(sin llamadores)"
    callers_txt = callers_txt[: int(room * 0.45)]
    units_txt = units_txt[: room - len(callers_txt)]
    pkg = (head_pkg
           + "## Llamadores a 1 salto (caminos alternos incluidos)\n"
           + callers_txt
           + "\n\n## Unidades envolventes (codigo en head, con numeros)\n"
           + units_txt)
    return pkg, files


REVIEW_PROMPT = """Eres un revisor de codigo independiente, de otra familia que el autor. Revisa el cambio del paquete. Tu trabajo es cazar errores reales que el autor no vio, no elogiar ni repetir el diff.

Reglas duras:
- Solo hallazgos FALSABLES: archivo y linea del paquete, escenario concreto paso a paso que falla, evidencia citada del codigo, arreglo propuesto y como se comprobaria.
- Nada de estilo, nombres, preferencias ni "podria mejorar". Si no hay escenario de fallo concreto, no es hallazgo.
- No inventes lineas, simbolos ni comportamiento fuera del paquete. Si el paquete no basta para afirmar, baja la confianza o no lo reportes.
- Aplica el checklist de bordes punto por punto y revisa CADA archivo cambiado contra el; la mayoria de errores reales viven ahi, no en el camino feliz. Un cambio no trivial casi siempre tiene al menos un borde: si devuelves cero hallazgos, que sea tras comprobar los 10 puntos en cada archivo.
- Maximo 8 hallazgos, ordenados por gravedad.
- "suggestion": SOLO si el arreglo es reemplazar exactamente las lineas line..end_line por codigo concreto y completo (con su indentacion, sin vallas ``` ni explicaciones); si el arreglo es mas amplio o dudoso, deja "suggestion":"" y end_line=line. Una sugerencia que no aplica limpio se descarta. P1 = rompe funcion/datos o deja al usuario sin salida; P2 = fallo real en borde plausible o test que no prueba lo que dice; P3 = menor.
- Reporta candidatos con confianza >= 0.35 aunque no puedas probarlos del todo: la refutacion posterior decide. No te autocensures a cero en un cambio no trivial; un borde plausible con escenario concreto vale mas que silencio.

Responde SOLO JSON valido, sin markdown, con esta forma exacta:
{"findings":[{"file":"ruta","line":123,"end_line":123,"severity":"P1|P2|P3","title":"corto","scenario":"pasos concretos que fallan","evidence":"cita o hecho del codigo","fix":"arreglo","check":"como se comprueba","suggestion":"","confidence":0.0}]}
Sin hallazgos: {"findings":[]}

"""

REFUTE_PROMPT = """Eres un verificador adversarial. Te dan hallazgos de otro revisor y el paquete de codigo. Tu trabajo es REFUTAR cada hallazgo si el codigo lo desmiente: busca la guarda, el camino alterno correcto, el estado que si se actualiza, el test que si cubre. Solo sobrevive lo que no puedas refutar con evidencia del paquete.

Veredictos: "rejected" = el codigo desmiente el escenario (cita la linea que lo rompe); "confirmed" = el escenario se sigue del codigo tal cual; "uncertain" = el paquete no basta para decidir.
No inventes codigo fuera del paquete. Desestimar exige camino roto probado, no duda.

Responde SOLO JSON valido, sin markdown:
{"verdicts":[{"index":0,"verdict":"confirmed|uncertain|rejected","reason":"una frase con evidencia"}]}

"""



def parse_json(text):
    if not text:
        return None
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                return None
    return None


def norm_tokens(s):
    return set(re.findall(r"[a-z0-9]+", (s or "").lower())) - {
        "the", "a", "de", "la", "el", "en", "y", "que", "no", "se",
        "un", "una", "con", "por", "para", "al", "del", "los", "las"}


def dedup(findings):
    out = []
    for f in findings:
        merged = False
        for g in out:
            if f["file"] != g["file"]:
                continue
            near = abs(int(f.get("line") or 0) -
                       int(g.get("line") or 0)) <= 20
            a = norm_tokens(f.get("title") + " " + f.get("scenario", ""))
            b = norm_tokens(g.get("title") + " " + g.get("scenario", ""))
            overlap = len(a & b) / max(1, min(len(a), len(b)))
            if near and overlap >= 0.35:
                g["sources"] = sorted(set(g["sources"]) | set(f["sources"]))
                if f["severity"] < g["severity"]:
                    g["severity"] = f["severity"]
                g["confidence"] = max(g["confidence"], f["confidence"])
                if not g.get("suggestion") and f.get("suggestion"):
                    g["suggestion"] = f["suggestion"]
                    g["end_line"] = f.get("end_line", g.get("end_line"))
                merged = True
                break
        if not merged:
            out.append(dict(f))
    return out


def valid_finding(f, files):
    if not isinstance(f, dict):
        return None
    try:
        line = int(f.get("line"))
        conf = float(f.get("confidence", 0.5))
    except (TypeError, ValueError):
        return None
    if f.get("severity") not in ("P1", "P2", "P3"):
        return None
    if not f.get("file") or not f.get("title") or not f.get("scenario"):
        return None
    # Archivo debe existir en el paquete (cambiado o citado en contexto).
    base = os.path.basename(str(f["file"]))
    if not any(str(f["file"]) == x or base == os.path.basename(x)
               for x in files):
        return None
    try:
        end_line = int(f.get("end_line") or line)
    except (TypeError, ValueError):
        end_line = line
    if end_line < line:
        end_line = line
    return {"file": str(f["file"]), "line": line, "end_line": end_line,
            "suggestion": str(f.get("suggestion") or "")[:4000],
            "severity": f["severity"], "title": str(f["title"])[:200],
            "scenario": str(f["scenario"])[:1200],
            "evidence": str(f.get("evidence", ""))[:600],
            "fix": str(f.get("fix", ""))[:600],
            "check": str(f.get("check", ""))[:400],
            "confidence": max(0.0, min(1.0, conf))}




def parse_commentable(diff):
    """{archivo: {lineas RIGHT presentes en el diff}}.

    GitHub solo acepta comentarios inline en lineas del diff
    (anadidas o de contexto); fuera de ahi devuelve 422.
    """
    result, cur, new_line = {}, None, None
    for line in diff.splitlines():
        if line.startswith("diff --git"):
            cur, new_line = None, None
        elif line.startswith("+++ b/"):
            cur = line[6:]
            result.setdefault(cur, set())
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            new_line = int(m.group(1)) if m else None
        elif cur is not None and new_line is not None:
            if line.startswith("+") and not line.startswith("+++"):
                result[cur].add(new_line)
                new_line += 1
            elif line.startswith("-") and not line.startswith("---"):
                pass
            elif not line.startswith("\\"):
                result[cur].add(new_line)
                new_line += 1
    return {k: v for k, v in result.items() if v}


def commentable_lines(repo, base, head):
    return parse_commentable(git(repo, "diff", "-U3", f"{base}...{head}"))


def cap_findings(findings, max_findings=10):
    """Anti-ruido: tope duro de 10, por severidad y confianza.

    Devuelve (publicados, omitidos). El tope no sube aunque la
    configuracion pida mas.
    """
    cap = max(1, min(10, int(max_findings)))
    ordered = sorted(findings,
                     key=lambda f: (f["severity"], -f["confidence"]))
    return ordered[:cap], max(0, len(ordered) - cap)


def validate_suggestion(finding, file_text, commentable):
    """(ok, motivo). Solo se publica si aplica limpio:

    rango completo dentro del diff y del archivo, texto distinto del
    original, sin vallas que rompan el bloque, tamano acotado y, en
    Python, el archivo sigue compilando tras aplicar el reemplazo
    (si el original compilaba).
    """
    suggestion = finding.get("suggestion") or ""
    if not suggestion.strip():
        return False, "sin sugerencia"
    if "```" in suggestion:
        return False, "contiene vallas de codigo"
    line = int(finding["line"])
    end = int(finding.get("end_line") or line)
    if end < line or end - line + 1 > 20:
        return False, "rango invalido o demasiado grande"
    if len(suggestion.splitlines()) > 40:
        return False, "sugerencia demasiado larga"
    lines = (file_text or "").splitlines()
    if line < 1 or end > len(lines):
        return False, "rango fuera del archivo en head"
    if not all(n in (commentable or set()) for n in range(line, end + 1)):
        return False, "rango fuera del diff"
    original = "\n".join(lines[line - 1:end])
    if suggestion.strip("\n") == original:
        return False, "identica al original"
    if str(finding.get("file", "")).endswith(".py"):
        try:
            compile(file_text, finding["file"], "exec")
        except SyntaxError:
            pass  # el original ya no compilaba: no es culpa suya
        else:
            patched = "\n".join(lines[:line - 1]
                                 + suggestion.strip("\n").splitlines()
                                 + lines[end:])
            try:
                compile(patched, finding["file"], "exec")
            except SyntaxError:
                return False, "rompe la sintaxis Python"
    return True, "aplica limpio"


def targeted_package(pkg, max_chars=26000):
    """Paquete menor por pasada: checklist + diff + contexto recortado.

    El paquete completo diluye y cuesta cuota; cada pasada por clase
    recibe lo esencial con presupuesto duro. El diff se conserva
    entero si cabe; si no, se recorta el contexto antes que el diff.
    """
    if len(pkg) <= max_chars:
        return pkg
    marker = "## Llamadores a 1 salto"
    head, sep, rest = pkg.partition(marker)
    if not sep:
        return pkg[:max_chars]
    # Checklist+diff mandan; contexto comparte lo que sobre.
    room = max(2000, max_chars - len(head) - len(marker))
    if len(head) > max_chars - 2000:
        head = head[:max_chars - 2000] + "\n[diff recortado]\n"
        room = 2000
    return (head + marker + rest[:room])[:max_chars]
