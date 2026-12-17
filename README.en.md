# revisor-pr

Free, **BYOK pre-PR code review** as a reusable GitHub Action. Two
independent AIs review the diff with repository context, a mandatory
edge-case checklist, and cross-refutation: each model tries to refute
the other's findings, and only confirmed or uncertain ones survive.
Falsifiable P1/P2/P3 findings as JSON, with file, line, concrete
scenario, evidence, fix, and how to check it.

[README en español](README.md)

## Start in 3 lines

Add one free key to your repo (**Settings → Secrets and variables →
Actions**; `GEMINI_API_KEY` from AI Studio or `GLM_API_KEY` from
Z.ai) and add to your workflow:

```yaml
      - uses: Alain314159/revisor-pr@v0.1.0
        env:
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
```

That is all: `reviewers: auto` detects which keys exist and uses up
to two providers. One key reviews solo; two from different families
get cross-refutation. Full copy-paste workflow in
[`examples/revisor-pr.yml`](examples/revisor-pr.yml); demo on this
repo in [`.github/workflows/demo.yml`](.github/workflows/demo.yml).

Everyone uses **their own keys** (BYOK): no key lives in this repo
or in the Action. Without keys, the Action sends your code nowhere.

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
| `mistral` | `MISTRAL_API_KEY` | `mistral-small-latest` | Free quota |
| `cohere` | `COHERE_API_KEY` | `command-r-08-2024` | Free quota |
| `together` | `TOGETHER_API_KEY` | Llama 3.3 70B Turbo | No |
| `fireworks` | `FIREWORKS_API_KEY` | Llama 3.3 70B | No |
| `cerebras` | `CEREBRAS_API_KEY` | `llama-3.3-70b` | Free quota |
| `sambanova` | `SAMBANOVA_API_KEY` | Llama 3.3 70B | Free quota |
| `nvidia` | `NVIDIA_API_KEY` | Llama 3.3 70B (NIM) | Free credits |
| `huggingface` | `HF_TOKEN` | Llama 3.3 70B | Free quota |
| `xai` | `XAI_API_KEY` | `grok-3-mini` | No |
| `perplexity` | `PERPLEXITY_API_KEY` | `sonar` | No |
| `ollama` | — (`OLLAMA_BASE_URL`, `OLLAMA_MODEL`) | `qwen2.5-coder:7b` | Local/self-hosted |
| `azure` | `AZURE_OPENAI_API_KEY` + `AZURE_OPENAI_ENDPOINT` + `AZURE_OPENAI_DEPLOYMENT` | your deployment | No |
| `bedrock` | `AWS_BEDROCK_API_KEY` (+ `AWS_REGION`, `BEDROCK_MODEL`) | Claude 3.5 Haiku | No |
| `generic` | `AI_API_KEY` + `AI_BASE_URL` + `AI_MODEL` | yours | Depends |

Override the model per provider with `<NAME>_MODEL` in `env`.
`generic` works with any OpenAI-compatible endpoint.

With two or more reviewers you get **cross-refutation**; with one,
findings stay `uncertain`. Recommended: two different model
families. Force specific providers with `reviewers: gemini,glm`
instead of auto-detection.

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
6. **PR publishing** (on `pull_request` events, opt out with
   `inline: "false"`, needs `permissions: pull-requests: write`):
   **one single review** per run with the inline comments,
   deduplicated across runs by fingerprint (already posted = never
   repeated, even if resolved), plus a **sticky summary** edited in
   place instead of stacking comments. Anti-noise: **at most 10
   findings** published (`max-findings`, hard cap 10); the rest only
   count in the summary, while blocking is decided on all of them.
   Findings outside the diff go to the summary only. **Applicable
   suggestions** ("Apply suggestion" button) are posted only when
   they validate cleanly: full range inside the diff and the file,
   different from the original, no code fences and, for Python, the
   file still compiles after applying. On the next run, **reactions**
   (👎 = likely false positive) and **resolved threads** on its own
   comments are summarized as learnings into the review package.
   Fork PR tokens are read-only: nothing is posted and the reason
   lands in the JSON without masking the verdict.

Optional layers when installed on the runner: `ast-grep`,
`index.scip` (scip-typescript), and a headless LSP client for
Volar v2 (Vue) and Kotlin with call hierarchy/references and a
graph with per-edge confidence (exact LSP vs heuristic; timeouts
degrade, never block). See [docs/capas.md](docs/capas.md).

## Executable evidence

It detects the repo's test command (pytest/unittest,
jest/vitest/mocha/node --test, go test, cargo test, Gradle/Maven) and
runs **only the tests affected** by the diff in a sandbox: timeout,
secret-free environment, temporary HOME, offline flags and isolated
network via `unshare -rn` when available. Results join the review
package before the AIs review and attach to each finding (`exec`,
`exec_evidence`): a failing affected test raises the finding's
confidence (+0.2); a passing one does not refute it (the test may not
cover the edge), it only slightly lowers confidence and deprioritizes
very-low-confidence findings. Infrastructure failures (missing
dependency, collection error, timeout) are inconclusive and move
nothing. Disable with `run-tests: "false"` (`test-timeout` defaults
to 300s); since it executes repo code, use checkout with
`persist-credentials: false`.

## Measure it yourself

Public, reproducible backtest: 20 cases with planted/known bugs and
clean cases, recall/precision per provider solo and for the
cross-refuting combo, with confidence intervals. `--dry-run`
validates the dataset with no keys. Methodology, limits and an
honest comparison with paid reviewers (CodeRabbit, Greptile, Qodo,
Copilot, Bugbot) in [docs/benchmark.md](docs/benchmark.md) and
[docs/comparativa.md](docs/comparativa.md) (Spanish).

## Privacy

The diff and context go to the AI provider you configure, with your
key. Some providers' free tiers may use data to improve their
products: use it on public repos or with providers whose policy you
accept. Keys only in secrets, never in code.

## Honesty

This is a net, not a guarantee: no AI reviewer catches everything,
and no benchmark numbers are published yet (the backtest is ready
to run with real keys; until then, any recall figure for this
project would be made up). Precision and recall depend on the
models you connect. Findings are marked unverified; adjudicate them
before fixing. No inline comments, no chat, no support. Zero
dependencies: Python 3.12 stdlib on the runner.

## License

MIT.
