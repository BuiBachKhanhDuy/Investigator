"""The one place that calls a report-writing model: Groq, Gemini or local Ollama, tried in order until one answers.

Env INVESTIGATOR_MODEL: comma-separated chain. INVESTIGATOR_MODEL=qwen3:4b keeps every message on this computer.
Embeddings never go through here: they are always local (embed.py).
"""
from __future__ import annotations

import os
import time

import requests

from db import ENV
from embed import ollama_post

CHAIN = [m.strip() for m in os.environ.get(
    "INVESTIGATOR_MODEL", "openai/gpt-oss-120b,gemini-3.5-flash-lite,qwen3:4b").split(",") if m.strip()]
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"
KEYS = {"groq": "groq_API_KEY", "gemini": "Gemini_API_KEY"}  # names in .env
NUM_CTX = 12288  # local model: prompt + answer
MAX_OUTPUT = 5000
CLOUD_TIMEOUT = 60  # seconds
MAX_WAIT = 20  # a rate limit that clears sooner than this is waited out once; a longer one moves on
RETRY_PAUSE = 5  # before the one retry of an overloaded server


class ModelError(RuntimeError):
    """One model could not answer. The message is short and safe to store and show."""


def provider(model: str) -> str:
    # shortcut: by name; an Ollama model with "/" in it (hf.co/...) would be taken for Groq
    return "gemini" if model.startswith("gemini") else "groq" if "/" in model else "ollama"


def strict(node):
    """Groq strict mode: every object lists all its fields as required and allows no others."""
    if isinstance(node, list):
        return [strict(v) for v in node]
    if not isinstance(node, dict):
        return node
    out = {k: strict(v) for k, v in node.items() if k != "title" or isinstance(v, dict)}
    if out.get("type") == "object":
        out["additionalProperties"], out["required"] = False, list(out.get("properties", {}))
    return out


def result(content: str, prompt_tokens, output_tokens, seconds: float, **more) -> dict:
    """Cloud answers in the shape of an Ollama reply, so callers read one format."""
    return {"message": {"content": content}, "prompt_eval_count": prompt_tokens, "eval_count": output_tokens,
            "eval_duration": int(seconds * 1e9), **more}


def groq(model: str, system: str, user: str, schema) -> dict:
    caps, waited = [MAX_OUTPUT, 3500], False  # a second cap gives a different answer at temperature 0
    while True:
        start = time.perf_counter()
        response = requests.post(GROQ_URL, timeout=CLOUD_TIMEOUT,
                                 headers={"Authorization": f"Bearer {ENV[KEYS['groq']]}"},
                                 json={"model": model, "temperature": 0, "max_completion_tokens": caps[0],
                                       "reasoning_effort": "none" if model.startswith("qwen/") else "low",
                                       "messages": [{"role": "system", "content": system},
                                                    {"role": "user", "content": user}],
                                       "response_format": {"type": "json_schema", "json_schema": {
                                           "name": "answer", "strict": True,
                                           "schema": strict(schema.model_json_schema())}}})
        seconds = time.perf_counter() - start
        if response.status_code == 429:
            wait = float(response.headers.get("retry-after") or MAX_WAIT + 1)
            if waited or wait > MAX_WAIT:
                raise ModelError("rate limit reached")
            waited = True
            time.sleep(wait)
            continue
        choice = response.json()["choices"][0] if response.ok else None
        bad = (choice["finish_reason"] == "length" if choice
               else response.status_code == 400 and "json_validate_failed" in response.text)
        if bad and len(caps) > 1:
            caps.pop(0)
            continue
        if bad:
            raise ModelError("no valid JSON after a retry")
        if not choice:
            raise ModelError(f"HTTP {response.status_code}")  # never the body: it names the account
        usage = response.json()["usage"]
        left = {k: response.headers.get(f"x-ratelimit-remaining-{k}") for k in ("requests", "tokens")}
        return result(choice["message"]["content"], usage["prompt_tokens"], usage["completion_tokens"], seconds,
                      quota_left=left)


def gemini(model: str, system: str, user: str, schema) -> dict:
    from google import genai
    from google.genai import errors
    client = genai.Client(api_key=ENV[KEYS["gemini"]], http_options={"timeout": CLOUD_TIMEOUT * 1000})
    for attempt in (1, 2):
        start = time.perf_counter()
        try:
            response = client.models.generate_content(model=model, contents=user, config={
                "system_instruction": system, "temperature": 0, "response_mime_type": "application/json",
                "response_schema": schema})
            break
        except errors.APIError as err:
            if err.code not in (500, 503) or attempt == 2:  # overloaded clears in seconds, the rest does not
                raise ModelError("rate limit reached" if err.code == 429 else f"HTTP {err.code}") from err
            time.sleep(RETRY_PAUSE)
        except Exception as err:  # the client raises its transport library's own timeout and network errors
            raise ModelError(type(err).__name__) from err
    usage = response.usage_metadata
    return result(response.text or "", usage.prompt_token_count,
                  (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0), time.perf_counter() - start)


def ollama(model: str, system: str, user: str, schema) -> dict:
    """Raises instead of returning a cut-off or silently truncated answer."""
    body = ollama_post(OLLAMA_CHAT_URL, {
        "model": model, "stream": False, "think": False, "format": schema.model_json_schema(),
        "truncate": False, "shift": False,  # a prompt that does not fit must fail, not lose its oldest evidence
        "options": {"temperature": 0, "num_ctx": NUM_CTX, "num_predict": MAX_OUTPUT},
        "keep_alive": 0,  # fresh writer per answer: a loaded one words the same prompt differently depending on the last one
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}, 900)
    if body.get("done_reason") == "length":
        raise ModelError(f"answer cut off after {body.get('eval_count')} tokens (num_ctx {NUM_CTX})")
    return body


PROVIDERS = {"groq": groq, "gemini": gemini, "ollama": ollama}


def chat(system: str, user: str, schema) -> dict:
    """The first answer that fits `schema` (a pydantic model), with who wrote it and which models failed before."""
    failed = []
    for model in CHAIN:
        name = provider(model)
        try:
            if name in KEYS and not ENV.get(KEYS[name]):
                raise ModelError("no API key in .env")
            body = PROVIDERS[name](model, system, user, schema)
            schema.model_validate_json(body["message"]["content"])
        except ValueError:  # pydantic's ValidationError, or a reply that is not JSON at all
            failed.append({"model": model, "error": "answer does not fit the schema"})
        except requests.RequestException as err:
            failed.append({"model": model, "error": type(err).__name__})
        except (RuntimeError, KeyError) as err:  # ModelError, or Ollama's "start it / pull it" message
            failed.append({"model": model, "error": str(err)})
        else:
            return {**body, "model": model, "provider": name, "failed": failed}
    raise RuntimeError("no model could answer: " + "; ".join(f"{f['model']}: {f['error']}" for f in failed))
