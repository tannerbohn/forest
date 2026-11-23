"""The one place Forest talks to a model server (for :autocomplete and :perspective).

Both features prompt a *base* (non-chat) model with plain text to continue, so
any base model works without prompt changes. To switch models, set in config:

- `llm_url`: the completion endpoint. Its path picks the request shape:
    - ending in `/api/generate` -> Ollama's native API (raw mode, no template)
    - anything else -> OpenAI-style text completions (`/v1/completions`), as
      served by llama.cpp, vLLM, LM Studio, Ollama and hosted base-model APIs
- `llm_model`: the model name the server knows it by.
- `llm_prompt_prefix`: text put before every prompt. Gemma base models expect
  `<bos>`; use "" for models (or servers) that add their own start token.

For hosted APIs, put the key in the FOREST_LLM_API_KEY environment variable
(sent as a Bearer token), not in config.json.
"""

import json
import os
import urllib.parse
import urllib.request

API_KEY_ENV = "FOREST_LLM_API_KEY"

# min_p scales with the top token's probability, so it keeps output coherent
# even at the raised temperatures of later options.
MIN_P = 0.05


def _is_ollama(url):
    return urllib.parse.urlparse(url).path.rstrip("/").endswith("/api/generate")


def complete(prompt, config, temperature=0.7, stop=("\n",), max_tokens=120, timeout=120):
    """Blocking raw completion of `prompt`; returns the generated text."""
    url, model = config.llm_url, config.llm_model
    prompt = config.llm_prompt_prefix + prompt
    if _is_ollama(url):
        payload = {
            "model": model,
            "prompt": prompt,
            "raw": True,  # skip Ollama's chat template
            "stream": False,
            "keep_alive": "30m",
            "options": {
                "temperature": temperature,
                "min_p": MIN_P,
                "num_predict": max_tokens,
                "stop": list(stop),
            },
        }
    else:
        payload = {
            "model": model,
            "prompt": prompt,
            "temperature": temperature,
            "min_p": MIN_P,
            "max_tokens": max_tokens,
            "stop": list(stop),
        }
    headers = {"Content-Type": "application/json"}
    key = os.environ.get(API_KEY_ENV)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read())
    return data["response"] if _is_ollama(url) else data["choices"][0]["text"]
