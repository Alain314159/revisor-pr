"""Proveedores BYOK: cada quien pega su API key en secrets de su repo.
Ninguna clave vive en este repo ni en la Action.

Soportados (clave por entorno -> modelo por defecto, cambiable):
  GEMINI_API_KEY     gemini-2.5-flash      (gratis con cuota)
  GLM_API_KEY        glm-4.7-flash         (gratis, Z.ai)
  OPENROUTER_API_KEY openrouter/free       (modelos :free)
  OPENAI_API_KEY     gpt-4o-mini
  ANTHROPIC_API_KEY  claude-haiku-4-5
  DEEPSEEK_API_KEY   deepseek-chat
  GROQ_API_KEY       llama-3.3-70b-versatile (gratis con cuota)
  AI_API_KEY + AI_BASE_URL + AI_MODEL: cualquier endpoint
  OpenAI-compatible (Together, Mistral, xAI, local, etc.)

Modelo por proveedor: <NOMBRE>_MODEL. Solo stdlib.
"""
import json
import os
import time
import urllib.error
import threading
import urllib.request


def _post(url, payload, headers, timeout):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _openai_compat(base_url, key, model, prompt, timeout):
    data = _post(base_url.rstrip("/") + "/chat/completions",
                 {"model": model, "temperature": 0.2, "max_tokens": 4096, "response_format": {"type": "json_object"},
                  "messages": [{"role": "user", "content": prompt}]},
                 {"Authorization": f"Bearer {key}"}, timeout)
    return data["choices"][0]["message"]["content"], None


# nombre: (env clave, base_url, modelo defecto)
COMPAT = {
    "glm": ("GLM_API_KEY", "https://api.z.ai/api/paas/v4", "glm-4.7-flash"),
    "openrouter": ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1",
                   "openrouter/free"),
    "openai": ("OPENAI_API_KEY", "https://api.openai.com/v1", "gpt-4o-mini"),
    "deepseek": ("DEEPSEEK_API_KEY", "https://api.deepseek.com/v1",
                 "deepseek-chat"),
    "groq": ("GROQ_API_KEY", "https://api.groq.com/openai/v1",
             "llama-3.3-70b-versatile"),
    "mistral": ("MISTRAL_API_KEY", "https://api.mistral.ai/v1",
                "mistral-small-latest"),
    "cohere": ("COHERE_API_KEY", "https://api.cohere.com/compatibility/v1",
               "command-r-08-2024"),
    "together": ("TOGETHER_API_KEY", "https://api.together.xyz/v1",
                 "meta-llama/Llama-3.3-70B-Instruct-Turbo"),
    "fireworks": ("FIREWORKS_API_KEY",
                  "https://api.fireworks.ai/inference/v1",
                  "accounts/fireworks/models/llama-v3p3-70b-instruct"),
    "cerebras": ("CEREBRAS_API_KEY", "https://api.cerebras.ai/v1",
                 "llama-3.3-70b"),
    "sambanova": ("SAMBANOVA_API_KEY", "https://api.sambanova.ai/v1",
                  "Meta-Llama-3.3-70B-Instruct"),
    "nvidia": ("NVIDIA_API_KEY", "https://integrate.api.nvidia.com/v1",
               "meta/llama-3.3-70b-instruct"),
    "huggingface": ("HF_TOKEN", "https://router.huggingface.co/v1",
                    "meta-llama/Llama-3.3-70B-Instruct"),
    "xai": ("XAI_API_KEY", "https://api.x.ai/v1", "grok-3-mini"),
    "perplexity": ("PERPLEXITY_API_KEY", "https://api.perplexity.ai",
                   "sonar"),
    # Ollama/self-hosted: base y modelo por entorno, clave opcional.
    "ollama": ("OLLAMA_API_KEY", "http://localhost:11434/v1",
               "qwen2.5-coder:7b"),
}


def _make_compat(name):
    env_key, base, default_model = COMPAT[name]

    def fn(prompt, timeout=240):
        key = os.environ.get(env_key) or (
            os.environ.get("ZAI_API_KEY", "") if name == "glm" else "")
        if not key and name != "ollama":
            return None, f"sin {env_key}"
        model = os.environ.get(name.upper() + "_MODEL", default_model)
        url = os.environ.get(name.upper() + "_BASE_URL", base)
        return _openai_compat(url, key or "ollama", model, prompt, timeout)
    return fn


def azure(prompt, timeout=240):
    """Azure OpenAI: AZURE_OPENAI_API_KEY, AZURE_OPENAI_ENDPOINT
    (https://tu-recurso.openai.azure.com), AZURE_OPENAI_DEPLOYMENT."""
    key = os.environ.get("AZURE_OPENAI_API_KEY", "")
    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
    deployment = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "")
    if not (key and endpoint and deployment):
        return None, ("azure necesita AZURE_OPENAI_API_KEY, "
                      "AZURE_OPENAI_ENDPOINT y AZURE_OPENAI_DEPLOYMENT")
    version = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-10-21")
    url = (f"{endpoint}/openai/deployments/{deployment}"
           f"/chat/completions?api-version={version}")
    data = _post(url, {"temperature": 0.2,
                       "messages": [{"role": "user", "content": prompt}]},
                 {"api-key": key}, timeout)
    return data["choices"][0]["message"]["content"], None


def bedrock(prompt, timeout=240):
    """AWS Bedrock Converse con API key de Bedrock (Bearer).
    AWS_BEDROCK_API_KEY, AWS_REGION (def. us-east-1),
    BEDROCK_MODEL (def. anthropic.claude-3-5-haiku-20241022-v1:0)."""
    key = os.environ.get("AWS_BEDROCK_API_KEY", "")
    if not key:
        return None, "sin AWS_BEDROCK_API_KEY"
    region = os.environ.get("AWS_REGION", "us-east-1")
    model = os.environ.get(
        "BEDROCK_MODEL", "anthropic.claude-3-5-haiku-20241022-v1:0")
    from urllib.parse import quote
    url = (f"https://bedrock-runtime.{region}.amazonaws.com/model/"
           f"{quote(model, safe='')}/converse")
    data = _post(url, {"messages": [{"role": "user",
                                     "content": [{"text": prompt}]}],
                       "inferenceConfig": {"temperature": 0.2,
                                           "maxTokens": 4096}},
                 {"Authorization": f"Bearer {key}"}, timeout)
    parts = data["output"]["message"]["content"]
    return "".join(p.get("text", "") for p in parts), None


def gemini(prompt, timeout=240):
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        return None, "sin GEMINI_API_KEY"
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent")
    data = _post(url, {"contents": [{"parts": [{"text": prompt}]}],
                       "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json", "maxOutputTokens": 4096}},
                 {"x-goog-api-key": key}, timeout)
    parts = data["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts), None


def anthropic(prompt, timeout=240):
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        return None, "sin ANTHROPIC_API_KEY"
    model = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-4-5")
    data = _post("https://api.anthropic.com/v1/messages",
                 {"model": model, "max_tokens": 4096, "temperature": 0.2,
                  "messages": [{"role": "user", "content": prompt}]},
                 {"x-api-key": key, "anthropic-version": "2023-06-01"},
                 timeout)
    return "".join(b.get("text", "") for b in data["content"]
                   if b.get("type") == "text"), None


def generic(prompt, timeout=240):
    key = os.environ.get("AI_API_KEY", "")
    base = os.environ.get("AI_BASE_URL", "")
    model = os.environ.get("AI_MODEL", "")
    if not (key and base and model):
        return None, "generic necesita AI_API_KEY, AI_BASE_URL y AI_MODEL"
    return _openai_compat(base, key, model, prompt, timeout)


PROVIDERS = {"gemini": gemini, "anthropic": anthropic, "generic": generic,
             "azure": azure, "bedrock": bedrock,
             **{name: _make_compat(name) for name in COMPAT}}


_LOCKS = {"glm": threading.Semaphore(1), "openrouter": threading.Semaphore(2)}

def call(name, prompt, timeout=240):
    """(texto, segundos, error). Reintenta 429/503 con espera corta.
    GLM free limita concurrencia (429 medido): 1 en vuelo."""
    lock = _LOCKS.get(name)
    if lock:
        lock.acquire()
    try:
        return _call(name, prompt, timeout)
    finally:
        if lock:
            lock.release()

def _call(name, prompt, timeout=240):
    start = time.time()
    fn = PROVIDERS[name]
    for attempt in (1, 2, 3):
        try:
            text, err = fn(prompt, timeout)
            if text:
                return text.strip(), round(time.time() - start, 1), None
            return None, round(time.time() - start, 1), err
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[-300:]
            if e.code in (429, 503) and attempt < 3:
                time.sleep(10 if attempt == 1 else 30)
                continue
            return None, round(time.time() - start, 1), f"HTTP {e.code}: {body}"
        except Exception as e:
            return None, round(time.time() - start, 1), \
                f"{type(e).__name__}: {e}"[:300]
    return None, round(time.time() - start, 1), "sin respuesta"


# Variables que deben estar presentes para que un proveedor cuente como
# configurado en modo auto. Ollama no lleva clave: solo cuenta si el
# usuario apunta explicitamente a su servidor.
KEY_ENVS = {
    "gemini": ("GEMINI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "azure": ("AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT",
              "AZURE_OPENAI_DEPLOYMENT"),
    "bedrock": ("AWS_BEDROCK_API_KEY",),
    "generic": ("AI_API_KEY", "AI_BASE_URL", "AI_MODEL"),
    "ollama": ("OLLAMA_BASE_URL",),
    **{name: (env,) for name, (env, _b, _m) in COMPAT.items()
       if name != "ollama"},
}
# Orden de preferencia en auto: gratuitos primero, familias distintas.
AUTO_ORDER = ("gemini", "glm", "groq", "cerebras", "openrouter",
              "mistral", "cohere", "sambanova", "nvidia",
              "huggingface", "deepseek", "openai", "anthropic",
              "together", "fireworks", "xai", "perplexity", "ollama",
              "azure", "bedrock", "generic")


def has_key(name, env=None):
    env = os.environ if env is None else env
    if name == "glm" and env.get("ZAI_API_KEY"):
        return True
    return all(env.get(v) for v in KEY_ENVS.get(name, ()))


def detect(env=None, limit=2):
    """Proveedores con clave presente, en orden de preferencia.

    Una sola clave basta (revision en solitario); con dos hay
    refutacion cruzada. Se corta en `limit` para no gastar cuota de
    todos los secrets que el repo tenga por otros motivos.
    """
    found = [n for n in AUTO_ORDER if has_key(n, env)]
    return found[:limit] if limit else found
