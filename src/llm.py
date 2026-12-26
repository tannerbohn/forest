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

The :perspective in-character check (`next_token_logprobs`) also needs the
server to return token logprobs (Ollama >= 0.12, llama.cpp, vLLM do).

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


def _post(prompt, config, options, openai_params, timeout, ollama_extra=None):
    """POST `prompt` to the configured server; returns (response JSON, is_ollama).
    Ollama gets `options` (plus top-level `ollama_extra`), others `openai_params`."""
    url = config.llm_url
    prompt = config.llm_prompt_prefix + prompt
    if _is_ollama(url):
        payload = {
            "model": config.llm_model,
            "prompt": prompt,
            "raw": True,  # skip Ollama's chat template
            "stream": False,
            "keep_alive": "30m",
            "options": options,
            **(ollama_extra or {}),
        }
    else:
        payload = {"model": config.llm_model, "prompt": prompt, **openai_params}
    headers = {"Content-Type": "application/json"}
    key = os.environ.get(API_KEY_ENV)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read()), _is_ollama(url)


def complete(prompt, config, temperature=0.7, stop=("\n",), max_tokens=120, timeout=120):
    """Blocking raw completion of `prompt`; returns the generated text."""
    params = {"temperature": temperature, "min_p": MIN_P, "stop": list(stop)}
    data, ollama = _post(
        prompt, config,
        {**params, "num_predict": max_tokens},
        {**params, "max_tokens": max_tokens},
        timeout,
    )
    return data["response"] if ollama else data["choices"][0]["text"]


def next_token_logprobs(prompt, config, top_k=20, timeout=60):
    """{token: logprob} for the `top_k` likeliest tokens to follow `prompt`
    (one greedy token is generated). Needs a server that returns logprobs."""
    data, ollama = _post(
        prompt, config,
        {"temperature": 0, "num_predict": 1},
        {"temperature": 0, "max_tokens": 1, "logprobs": top_k},
        timeout,
        ollama_extra={"logprobs": True, "top_logprobs": top_k},
    )
    if ollama:
        first = (data.get("logprobs") or [{}])[0]
        return {t["token"]: t["logprob"] for t in first.get("top_logprobs", [])}
    lp = data["choices"][0].get("logprobs") or {}
    return dict((lp.get("top_logprobs") or [{}])[0])
