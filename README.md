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
5. **Salida**: `revisor-pr.json`, resumen en el job y outputs
   `findings` / `blocking`. El job falla si hay bloqueantes según
   `fail-on` (vacío = nunca falla, solo informa).

Capas opcionales si están instaladas en el runner: `ast-grep`
(referencias estructurales) y detección de `index.scip`
(scip-typescript), Volar y Kotlin LSP. Ver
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

## Honestidad

Esto es una red, no una garantía: ningún revisor IA caza todo.
Precisión y recall dependen de los modelos que conectes. Los
hallazgos llegan marcados `verificado: false`; adjudícalos antes de
corregir. Sin dependencias: Python 3.12 stdlib en el runner.

## Licencia

MIT.
