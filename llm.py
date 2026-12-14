"""Every model API call goes through here: one retry policy, and the report writers tried in order until one answers.

Env INVESTIGATOR_MODEL: comma-separated writer chain. Names starting "gemini" are Gemini, the rest are Groq.
Embeddings (embed.py) use the same retry policy.
"""
from __future__ import annotations

import os
import re
import time

import requests

from db import ENV

CHAIN = [m.strip() for m in os.environ.get(
    "INVESTIGATOR_MODEL", "gemini-3.5-flash-lite,openai/gpt-oss-120b,qwen/qwen3.8-27b").split(",") if m.strip()]
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
KEYS = {"groq": "groq_API_KEY", "gemini": "Gemini_API_KEY", "cloudflare": "CLOUDFLARE_API_KEY"}  # names in .env
MAX_OUTPUT = 5000
CLOUD_TIMEOUT = 60  # seconds
MAX_WAIT = 20  # a rate limit that clears sooner than this is waited out once; a longer one moves on
RETRY_PAUSE = 5  # before the one retry of an overloaded or unreachable server
REST = 60  # a rate-limited model that does not say for how long is left alone this many seconds
COOLDOWN: dict[str, float] = {}  # model -> monotonic time before which it is not asked again


class ModelError(RuntimeError):
    """One model could not answer. The message is short and safe to store and show."""


class Failed(Exception):
    """One HTTP attempt failed. status None: no response at all (timeout, network)."""

    def __init__(self, status: int | None, retry_after: float | None = None, name: str = ""):
        super().__init__(name or f"HTTP {status}")
        self.status, self.retry_after = status, retry_after


def retry_delay(headers, body: str) -> float | None:
    """Seconds the server asks to wait: the Retry-After header, or Google's retryDelay in the error body."""
    found = headers.get("retry-after")
    if not found:
        match = re.search(r"retryDelay['\"]?:\s*['\"](\d+(?:\.\d+)?)s", body or "")
        found = match and match[1]
    try:
        return float(found) if found else None
    except ValueError:  # an HTTP date
        return None


def with_retry(model: str, once, attempts: int = 2, max_wait: float = MAX_WAIT):
    """once() makes one request and raises Failed. 429: wait if short, else rest the model. 5xx or no answer: try
    again. Anything else (bad key, bad request) would fail the same way twice, so it is not retried."""
    if time.monotonic() < COOLDOWN.get(model, 0):
        raise ModelError("resting after a rate limit")
    for attempt in range(1, attempts + 1):
        try:
            return once()
        except Failed as err:
            last = attempt == attempts
            if err.status == 429:
                wait = REST if err.retry_after is None else err.retry_after
                if not last and wait <= max_wait:
                    time.sleep(wait)
                    continue
                COOLDOWN[model] = time.monotonic() + wait
                raise ModelError("rate limit reached") from err
            if err.status is None or err.status >= 500:
                if not last:
                    time.sleep(RETRY_PAUSE)
                    continue
                raise ModelError(str(err)) from err
            raise ModelError(f"{err}: check the API key and the request") from err  # never the body: it names the account


def post(url: str, headers: dict, payload: dict, timeout: float = CLOUD_TIMEOUT):
    """One POST. Returns the response when the caller can use it (success, or a 400 to inspect)."""
    try:
        response = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.RequestException as err:
        raise Failed(None, name=type(err).__name__) from err
    if not response.ok and response.status_code != 400:
        raise Failed(response.status_code, retry_delay(response.headers, response.text))
    return response


def key(name: str) -> str:
    if not ENV.get(KEYS[name]):
        raise ModelError("no API key in .env")
    return ENV[KEYS[name]]


def provider(model: str) -> str:
    return "cloudflare" if model.startswith("@cf/") else "gemini" if model.startswith("gemini") else "groq"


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
    return {"message": {"content": content}, "prompt_eval_count": prompt_tokens, "eval_count": output_tokens,
            "eval_duration": int(seconds * 1e9), **more}


def groq(model: str, system: str, user: str, schema) -> dict:
    headers = {"Authorization": f"Bearer {key('groq')}"}
    caps = [MAX_OUTPUT, 3500]  # a second cap gives a different answer at temperature 0
    while True:
        payload = {"model": model, "temperature": 0, "max_completion_tokens": caps[0],
                   "reasoning_effort": "none" if model.startswith("qwen/") else "low",
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                   "response_format": {"type": "json_schema", "json_schema": {
                       "name": "answer", "strict": True, "schema": strict(schema.model_json_schema())}}}
        start = time.perf_counter()
        response = with_retry(model, lambda: post(GROQ_URL, headers, payload))
        seconds = time.perf_counter() - start
        choice = response.json()["choices"][0] if response.ok else None
        bad = choice["finish_reason"] == "length" if choice else "json_validate_failed" in response.text
        if bad and len(caps) > 1:
            caps.pop(0)
            continue
        if bad:
            raise ModelError("no valid JSON after a retry")
        if not choice:
            raise ModelError(f"HTTP {response.status_code}")
        usage = response.json()["usage"]
        left = {k: response.headers.get(f"x-ratelimit-remaining-{k}") for k in ("requests", "tokens")}
        return result(choice["message"]["content"], usage["prompt_tokens"], usage["completion_tokens"], seconds,
                      quota_left=left)


def gemini(model: str, system: str, user: str, schema) -> dict:
    from google import genai
    from google.genai import errors
    client = genai.Client(api_key=key("gemini"), http_options={"timeout": CLOUD_TIMEOUT * 1000})

    def once():
        try:
            return client.models.generate_content(model=model, contents=user, config={
                "system_instruction": system, "temperature": 0, "response_mime_type": "application/json",
                "response_schema": schema})
        except errors.APIError as err:
            raise Failed(err.code, retry_delay({}, str(err))) from err
        except Exception as err:  # the client raises its transport library's own timeout and network errors
            raise Failed(None, name=type(err).__name__) from err

    start = time.perf_counter()
    response = with_retry(model, once)
    usage = response.usage_metadata
    return result(response.text or "", usage.prompt_token_count,
                  (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0), time.perf_counter() - start)


PROVIDERS = {"groq": groq, "gemini": gemini}


def chat(system: str, user: str, schema) -> dict:
    """The first answer that fits `schema` (a pydantic model), with who wrote it and which models failed before."""
    failed = []
    for model in CHAIN:
        name = provider(model)
        try:
            body = PROVIDERS[name](model, system, user, schema)
            schema.model_validate_json(body["message"]["content"])
        except ValueError:  # pydantic's ValidationError, or a reply that is not JSON at all
            failed.append({"model": model, "error": "answer does not fit the schema"})
        except (ModelError, KeyError) as err:
            failed.append({"model": model, "error": str(err)})
        else:
            return {**body, "model": model, "provider": name, "failed": failed}
    raise RuntimeError("no model could answer: " + "; ".join(f"{f['model']}: {f['error']}" for f in failed))
