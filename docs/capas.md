# Capas de contexto

La capa siempre activa es determinista y no necesita instalar nada:
diff + unidad envolvente de cada hunk + llamadores a 1 salto
(`git grep` de símbolos tocados) + checklist de bordes.

Capas opcionales, detectadas en el runner. Si faltan, se anota en el
resumen y la revisión sigue; ninguna bloquea.

## ast-grep

Referencias estructurales de los símbolos tocados. Instálalo en tu
workflow antes de la Action:

```yaml
- run: npm i -g @ast-grep/cli
```

## scip-typescript

Referencias exactas con precisión de compilador para `.ts`. Genera
`index.scip` en tu workflow y déjalo en la raíz del repo:

```yaml
- run: npx @sourcegraph/scip-typescript index
```

No lee `.vue`; para Vue, Volar.

## Volar v2 (Vue) y Kotlin LSP: cliente headless

Cliente LSP propio (JSON-RPC sobre stdio, sin dependencias) en
`src/revisor_pr/lsp.py`. Para cada símbolo tocado pide
`prepareCallHierarchy` + `incomingCalls`/`outgoingCalls`; si el
servidor no soporta call hierarchy o no devuelve ítems, cae a
`textDocument/references`. Solo arranca el servidor si hay archivos
de su lenguaje (`.vue/.ts/.tsx/.js` o `.kt/.kts`) cambiados o en el
repo.

Instálalos en tu workflow antes de la Action:

```yaml
# Vue (Volar v2; typescript aporta el tsdk que Volar necesita)
- run: npm i -g @vue/language-server@2 typescript
# Kotlin: el binario kotlin-lsp (JetBrains) o kotlin-language-server
# (fwcd) en el PATH; en runners públicos (4 vCPU, 16 GB) cabe bien,
# en privados vigila los minutos.
```

Volar se inicializa con `vue.hybridMode: false` (atiende `.vue` y
TS/JS él solo, sin tsserver aparte) y `typescript.tsdk` detectado
en `node_modules/typescript/lib` del repo o junto al binario global
(forzable con `REVISOR_TSDK`). Comandos forzables con
`REVISOR_LSP_VUE_CMD` y `REVISOR_LSP_KOTLIN_CMD`.

### Grafo con confianza por arista

El paquete incluye un grafo llamador → llamado; cada arista lleva
su confianza y su fuente, para que el revisor sepa qué es exacto y
qué es sospecha:

| Confianza | Origen |
|---|---|
| 0.98 | Exacta LSP: call hierarchy incoming/outgoing |
| 0.90 | Exacta LSP: references (referencia real, no siempre llamada) |
| 0.45 | Heurística regex (puede ser comentario, string u homónimo) |

Si una arista heurística la confirma el LSP, sube a la confianza
exacta y conserva ambas fuentes.

### Timeouts: degradar, nunca bloquear

Presupuesto total configurable con la entrada `lsp-timeout`
(defecto 120 s, repartido entre servidores; `0` desactiva el LSP) y
timeout por petición. Si un servidor tarda, crashea, no arranca o
agota el presupuesto, ese símbolo/servidor degrada a references o a
la heurística y se anota en el resumen (`Capas: ...`); la revisión
sigue siempre.

SCIP para Kotlin/Android hoy está bloqueado por versión de Kotlin y
AGP en proyectos recientes; por eso Kotlin va por LSP.

## Hoja de ruta

- Comentarios inline en el PR (hoy: JSON + resumen del job).
- Backtest público de precisión/recall por proveedor: hecho, ver [benchmark.md](benchmark.md).

## Deterministas fase 1-2
gitleaks binario instalado por la Action + redaccion de secretos
antes de enviar nada a la IA; OSV solo delta de manifiestos tocados;
ast-grep con reglas propias; Semgrep solo reglas propias del repo
(.revisor-pr/semgrep.yml); CodeQL opt-in ingiriendo codeql.sarif
(gratis solo repos publicos); tests en job/sandbox sin secretos.
Consenso multi-revisor con votos, agentes por hipotesis, router de
esfuerzo, filtro de precision y learnings en .revisor-pr/.
