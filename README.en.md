# revisor-pr

Free, **BYOK pre-PR code review** as a reusable GitHub Action. Two
independent AIs review the diff with repository context, a mandatory
edge-case checklist, and cross-refutation: each model tries to refute
the other's findings, and only confirmed or uncertain ones survive.
Falsifiable P1/P2/P3 findings as JSON, with file, line, concrete
scenario, evidence, fix, and how to check it.

[README en español](README.md)

## Use

1. Get one or two free API keys (below).
2. Add them to your repo: **Settings → Secrets and variables → Actions**.
3. Copy [`examples/revisor-pr.yml`](examples/revisor-pr.yml) to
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

Everyone uses **their own keys**: no key lives in this repo or in the
Action. Without keys, the Action sends your code nowhere.

## Supported AIs (BYOK)

| `reviewers` | Secret | Default model | Free |
|---|---|---|---|
| `gemini` | `GEMINI_API_KEY` | `gemini-2.5-flash` | Yes, daily quota (AI Studio) |
| `glm` | `GLM_API_KEY` | `glm-4.7-flash` | Yes (Z.ai) |
| `openrouter` | `OPENROUTER_API_KEY` | `openrouter/free` | `:free` models |
| `groq` | `GROQ_API_KEY` | `llama-3.3-70b-versatile` | Yes, with quota |
| `openai` | `OPENAI_API_KEY` | `gpt-4o-mini` | No |
| `anthropic` | `ANTHROPIC_API_KEY` | `claude-haiku-4-5` | No |
| `deepseek` | `DEEPSEEK_API_KEY` | `deepseek-chat` | No |
| `generic` | `AI_API_KEY` + `AI_BASE_URL` + `AI_MODEL` | yours | Depends |

Override the model per provider with `<NAME>_MODEL` in `env`.
`generic` works with any OpenAI-compatible endpoint.

With two or more reviewers you get **cross-refutation**; with one,
findings stay `uncertain`. Recommended: two different model families.

## How it reviews

1. **Deterministic context package** (no AI): full diff, enclosing
   unit of each hunk with line numbers, one-hop callers of touched
   symbols, and the edge checklist.
2. **Mandatory edge checklist**: activity recreation/process death,
   short windows/landscape/large fonts, alternate paths that skip the
   new logic (shuffle, regenerate, cache), already-shown state that
   never updates, empty inputs, sentinel values (`<unknown>`, -1),
   types/MIME/units, tests that don't prove what they claim,
   concurrency, and errors/permissions.
3. **Independent review** per AI: falsifiable findings only, max 8,
   no style opinions. Invented files are dropped by schema.
4. **Dedup and cross-refutation**: `confirmed` / `uncertain` /
   `rejected` verdicts with evidence.
5. **Output**: `revisor-pr.json`, job summary, and `findings` /
   `blocking` outputs. The job fails on blocking severities per
   `fail-on` (empty = report only).

Optional layers when installed on the runner: `ast-grep` and
detection of `index.scip` (scip-typescript), Volar, and Kotlin LSP.
See [docs/capas.md](docs/capas.md).

## Privacy

The diff and context go to the AI provider you configure, with your
key. Some providers' free tiers may use data to improve their
products: use it on public repos or with providers whose policy you
accept. Keys only in secrets, never in code.

## Honesty

This is a net, not a guarantee: no AI reviewer catches everything.
Precision and recall depend on the models you connect. Findings are
marked unverified; adjudicate them before fixing. Zero dependencies:
Python 3.12 stdlib on the runner.

## License

MIT.
