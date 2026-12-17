# revisor-pr

[![CI](https://github.com/Alain314159/revisor-pr/actions/workflows/ci.yml/badge.svg)](https://github.com/Alain314159/revisor-pr/actions/workflows/ci.yml)
[![MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Revisión de código pre-PR gratuita.** Dos IA independientes
revisan tu diff con contexto del repo y un checklist de bordes
obligatorio; cada una intenta refutar los hallazgos de la otra y
solo sobreviven los que aguantan. Hallazgos falsables P1/P2/P3 en
JSON, con archivo, línea, escenario concreto, evidencia, arreglo y
cómo comprobarlo. Sin tarjeta, sin trial: **una clave gratuita
basta** y el proveedor se detecta solo.

[English README](README.en.md) ·
[Benchmark reproducible](docs/benchmark.md) ·
[Comparativa honesta vs pago](docs/comparativa.md)

## Empieza en 3 líneas

Pega una clave gratuita en tu repo (**Settings → Secrets and
variables → Actions**; `GEMINI_API_KEY` de AI Studio o `GLM_API_KEY`
de Z.ai) y añade a tu workflow:

```yaml
      - uses: Alain314159/revisor-pr@v0.1.0
        env:
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
```

Eso es todo: `reviewers: auto` detecta qué claves hay y usa hasta
dos proveedores. Con una, revisa en solitario; con dos de familias
distintas, hay refutación cruzada. Workflow completo listo para
copiar en [`examples/revisor-pr.yml`](examples/revisor-pr.yml), y
demo sobre este repo en
[`.github/workflows/demo.yml`](.github/workflows/demo.yml)
(`workflow_dispatch`, no bloquea nunca).

Lo que recibes en el resumen del job y en `revisor-pr.json`:

> - **P2** `src/player.js:6` Shuffle reproduce excluidas — con
>   excluidas marcadas, shuffle construye la cola desde `tracks`
>   sin filtrar *(verdict: confirmed, fuentes: gemini,glm)*

Cada quien usa **sus propias claves** (BYOK): ninguna clave vive en
este repo ni en la Action. Sin claves, la Action no envía código a
nadie y falla con un mensaje que dice qué pegar.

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
endpoint OpenAI-compatible. Para forzar proveedores concretos en
vez de autodetección: `reviewers: gemini,glm`.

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
5. **Salida**: `revisor-pr.json`, resumen en el job y outputs
   `findings` / `blocking`. El job falla si hay bloqueantes según
   `fail-on` (vacío = nunca falla, solo informa).

Capas opcionales si están instaladas en el runner: `ast-grep`
(referencias estructurales) y detección de `index.scip`
(scip-typescript), Volar y Kotlin LSP. Ver
[docs/capas.md](docs/capas.md). La capa siempre activa es el paquete
determinista.

## Mídelo tú mismo

Backtest público y reproducible: 20 casos con fallos
plantados/conocidos y casos limpios, recall/precisión por proveedor
en solitario y del combo con refutación, con intervalos de
confianza. Sin claves, `--dry-run` valida el dataset y cuenta las
llamadas. Metodología y límites en
[docs/benchmark.md](docs/benchmark.md); comparación con
CodeRabbit/Greptile/Qodo/Copilot/Bugbot en
[docs/comparativa.md](docs/comparativa.md).

## Privacidad

El diff y el contexto salen hacia el proveedor de IA que configures,
con tu clave. Los niveles gratuitos de algunos proveedores pueden
usar los datos para mejorar sus productos: úsalo en repos públicos o
con proveedores cuya política aceptes, o apunta a un modelo local
con `ollama` y el código no sale del runner. Nunca pegues claves en
el código; solo en secrets.

## Entradas

| Entrada | Defecto | Qué es |
|---|---|---|
| `base` | `origin/main` | Ref base del diff |
| `head` | `HEAD` | Ref a revisar |
| `reviewers` | `auto` | `auto` detecta claves en secrets (máx. 2); o lista `gemini,glm` |
| `fail-on` | `P1,P2` | Severidades que hacen fallar el job |
| `budget` | `42000` | Caracteres del paquete de contexto |
| `timeout` | `240` | Segundos por llamada a la IA |
| `output` | `revisor-pr.json` | Ruta del JSON |

## Honestidad

Esto es una red, no una garantía: ningún revisor IA caza todo, y
todavía no hay cifras de benchmark publicadas (el backtest está
listo para correr con claves reales; hasta entonces, cualquier
recall que veas de este proyecto sería inventado). Precisión y
recall dependen de los modelos que conectes. Los hallazgos llegan
marcados `verificado: false`; adjudícalos antes de corregir. Sin
dependencias: Python 3.12 stdlib en el runner. Sin comentarios
inline, sin chat, sin soporte: si necesitas eso, la
[comparativa](docs/comparativa.md) dice qué pagar.

## Licencia

MIT.
