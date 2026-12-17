# revisor-pr

Revisión de código **pre-PR gratuita y BYOK** como GitHub Action
reutilizable. Dos IA independientes revisan el diff con contexto del
repositorio, un checklist de bordes obligatorio y refutación cruzada:
cada modelo intenta refutar los hallazgos del otro y solo sobreviven
los confirmados o inciertos. Hallazgos falsables P1/P2/P3 en JSON,
con archivo, línea, escenario concreto, evidencia, arreglo y cómo
comprobarlo.

[English README](README.en.md)

## Uso

1. Consigue una o dos API keys gratuitas (abajo).
2. Pégalas en tu repo: **Settings → Secrets and variables → Actions**.
3. Copia [`examples/revisor-pr.yml`](examples/revisor-pr.yml) a
   `.github/workflows/revisor-pr.yml`.

```yaml
- uses: Alain314159/revisor-pr@v0.1.0
  with:
    base: origin/${{ github.base_ref }}
    reviewers: gemini,glm
    fail-on: P1,P2
  env:
    GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
    GLM_API_KEY: ${{ secrets.GLM_API_KEY }}
```

El workflow necesita `permissions: pull-requests: write` para
publicar en el PR (ver el ejemplo completo).

Cada quien usa **sus propias claves**: ninguna clave vive en este
repo ni en la Action. Sin claves, la Action no envía código a nadie.

## IA compatibles (BYOK)

| `reviewers` | Secret | Modelo por defecto | Gratis |
|---|---|---|---|
| `gemini` | `GEMINI_API_KEY` | `gemini-2.5-flash` | Sí, cuota diaria (AI Studio) |
| `glm` | `GLM_API_KEY` | `glm-4.7-flash` | Sí (Z.ai) |
| `openrouter` | `OPENROUTER_API_KEY` | `openrouter/free` | Modelos `:free` |
| `groq` | `GROQ_API_KEY` | `llama-3.3-70b-versatile` | Sí, con cuota |
| `openai` | `OPENAI_API_KEY` | `gpt-4o-mini` | No |
| `anthropic` | `ANTHROPIC_API_KEY` | `claude-haiku-4-5` | No |
| `deepseek` | `DEEPSEEK_API_KEY` | `deepseek-chat` | No |
| `mistral` | `MISTRAL_API_KEY` | `mistral-small-latest` | Cuota gratuita |
| `cohere` | `COHERE_API_KEY` | `command-r-08-2024` | Cuota gratuita |
| `together` | `TOGETHER_API_KEY` | Llama 3.3 70B Turbo | No |
| `fireworks` | `FIREWORKS_API_KEY` | Llama 3.3 70B | No |
| `cerebras` | `CEREBRAS_API_KEY` | `llama-3.3-70b` | Cuota gratuita |
| `sambanova` | `SAMBANOVA_API_KEY` | Llama 3.3 70B | Cuota gratuita |
| `nvidia` | `NVIDIA_API_KEY` | Llama 3.3 70B (NIM) | Créditos gratis |
| `huggingface` | `HF_TOKEN` | Llama 3.3 70B | Cuota gratuita |
| `xai` | `XAI_API_KEY` | `grok-3-mini` | No |
| `perplexity` | `PERPLEXITY_API_KEY` | `sonar` | No |
| `ollama` | — (`OLLAMA_BASE_URL`, `OLLAMA_MODEL`) | `qwen2.5-coder:7b` | Local/self-hosted |
| `azure` | `AZURE_OPENAI_API_KEY` + `AZURE_OPENAI_ENDPOINT` + `AZURE_OPENAI_DEPLOYMENT` | tu deployment | No |
| `bedrock` | `AWS_BEDROCK_API_KEY` (+ `AWS_REGION`, `BEDROCK_MODEL`) | Claude 3.5 Haiku | No |
| `generic` | `AI_API_KEY` + `AI_BASE_URL` + `AI_MODEL` | el tuyo | Depende |

Modelo por proveedor con `<NOMBRE>_MODEL` en `env`
(ej. `GEMINI_MODEL: gemini-2.5-pro`). `generic` sirve para cualquier
endpoint OpenAI-compatible: Together, Mistral, xAI, un servidor local…

Con dos o más revisores hay **refutación cruzada**; con uno, los
hallazgos quedan `uncertain`. Recomendado: dos de familias distintas.

## Cómo revisa

1. **Paquete de contexto determinista** (sin IA): diff completo,
   unidad envolvente de cada hunk (función/clase con números de
   línea), llamadores a 1 salto de los símbolos tocados y el
   checklist de bordes.
2. **Checklist de bordes obligatorio**: recreación de actividad y
   muerte de proceso, ventana baja/landscape/fuente grande, caminos
   alternos que saltan la lógica nueva (shuffle, regenerar, caché),
   estado ya mostrado que no se actualiza, entradas vacías, valores
   centinela (`<unknown>`, -1), tipos/MIME/unidades, tests que no
   prueban lo que dicen, concurrencia y errores/permisos.
3. **Revisión independiente** por cada IA: solo hallazgos falsables,
   máximo 8, sin estilo ni preferencias. Archivos inventados se
   descartan por esquema.
4. **Deduplicación y refutación cruzada**: veredicto
   `confirmed` / `uncertain` / `rejected` con evidencia. Desestimar
   exige el camino roto probado, no duda.
5. **Evidencia ejecutable**: detecta el comando de tests del repo
   (pytest/unittest, jest/vitest/mocha/node --test, go test, cargo
   test, Gradle/Maven) y corre **solo los tests afectados** por el
   diff en sandbox: timeout, entorno sin secretos, HOME temporal,
   flags offline y red aislada con `unshare -rn` si está disponible.
   El resultado entra en el paquete antes de revisar y se adjunta a
   cada hallazgo (`exec`, `exec_evidence`): un test afectado que
   falla sube la confianza del hallazgo (+0,2); que pase no lo refuta
   (el test puede no cubrir el borde), solo baja un poco la confianza
   y deprioriza los de confianza muy baja. Fallos de infraestructura
   (dependencia ausente, colección, timeout) cuentan como
   inconclusos y no mueven nada. Desactivable con `run-tests: "false"`;
   como ejecuta código del repo, usa checkout con
   `persist-credentials: false`.
6. **Salida**: `revisor-pr.json`, resumen en el job y outputs
   `findings` / `blocking`. El job falla si hay bloqueantes según
   `fail-on` (vacío = nunca falla, solo informa).
6. **Publicación en el PR** (en eventos `pull_request`, desactivable
   con `inline: "false"`): **una sola review** por corrida con los
   comentarios inline, deduplicados entre corridas por huella (si ya
   se publicó, no se repite aunque el hilo esté resuelto) y un
   **resumen sticky** que se edita en cada corrida en vez de apilar
   comentarios. Anti-ruido: **máximo 10 hallazgos** publicados
   (`max-findings`, tope duro 10); el resto solo cuenta en el
   resumen, y bloquear se decide con todos. Hallazgos fuera del diff
   van solo en el resumen (GitHub no acepta inline ahí). Las
   **sugerencias aplicables** (botón "Apply suggestion") solo se
   publican si validan limpio: rango completo dentro del diff y del
   archivo, texto distinto del original, sin vallas y, en Python,
   el archivo sigue compilando tras aplicarlas. En la siguiente
   corrida, las **reacciones** (👎 = probable falso positivo) y los
   **hilos resueltos** de comentarios propios se resumen como
   aprendizajes y entran en el paquete de revisión. En PRs de forks
   el token es de solo lectura: no se publica y el motivo queda en
   el JSON, sin tapar el veredicto.

Capas opcionales si están instaladas en el runner: `ast-grep`
(referencias estructurales), `index.scip` (scip-typescript) y
cliente LSP headless de Volar v2 (Vue) y Kotlin con call
hierarchy/references y grafo con confianza por arista (exacta
LSP vs heurística; los timeouts degradan, nunca bloquean). Ver
[docs/capas.md](docs/capas.md). La capa siempre activa es el paquete
determinista.

## Privacidad

El diff y el contexto salen hacia el proveedor de IA que configures,
con tu clave. Los niveles gratuitos de algunos proveedores pueden
usar los datos para mejorar sus productos: úsalo en repos públicos o
con proveedores cuya política aceptes. Nunca pegues claves en el
código; solo en secrets.

## Entradas

| Entrada | Defecto | Qué es |
|---|---|---|
| `base` | `origin/main` | Ref base del diff |
| `head` | `HEAD` | Ref a revisar |
| `reviewers` | `gemini,glm` | Proveedores separados por coma |
| `fail-on` | `P1,P2` | Severidades que hacen fallar el job |
| `budget` | `42000` | Caracteres del paquete de contexto |
| `timeout` | `240` | Segundos por llamada a la IA |
| `output` | `revisor-pr.json` | Ruta del JSON |
| `lsp-timeout` | `120` | Presupuesto total LSP (Volar/Kotlin), s; 0 lo desactiva |
| `run-tests` | `true` | Tests afectados en sandbox como evidencia |
| `test-timeout` | `300` | Timeout total de esos tests, segundos |
| `inline` | `true` | Publicar inline + resumen sticky en el PR |
| `max-findings` | `10` | Tope anti-ruido (máximo 10) |
| `github-token` | `github.token` | Token para publicar en el PR |

## Honestidad

Esto es una red, no una garantía: ningún revisor IA caza todo.
Precisión y recall dependen de los modelos que conectes. Los
hallazgos llegan marcados `verificado: false`; adjudícalos antes de
corregir. Sin dependencias: Python 3.12 stdlib en el runner.

## Licencia

MIT.
