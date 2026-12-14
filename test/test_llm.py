"""The model chain: who is tried, in what order, and what is kept when one fails. No network."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import llm  # noqa: E402
from investigator import Answer  # noqa: E402

GOOD = json.dumps({"answer": "a", "evidence_citations": []})


class Reply:
    def __init__(self, status, body="", headers=None):
        self.status_code, self.ok, self.text, self.headers = status, status == 200, body, headers or {}

    def json(self):
        return {"choices": [{"finish_reason": "stop", "message": {"content": self.text}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2}}


def run(replies, chain=("openai/x", "gemini-x", "local:1"), keys=None):
    """replies: what Groq's HTTP calls return, in order. Gemini always fails here; the local model always answers."""
    sent, waits = [], []
    real = llm.CHAIN, llm.ENV, llm.requests.post, llm.time.sleep, dict(llm.PROVIDERS)

    def gemini(*a):
        raise llm.ModelError("HTTP 503")

    llm.CHAIN = list(chain)
    llm.ENV = {"groq_API_KEY": "k", "Gemini_API_KEY": "k"} if keys is None else keys
    llm.requests.post = lambda url, **kw: sent.append(kw["json"]) or replies[len(sent) - 1]
    llm.time.sleep = waits.append
    llm.PROVIDERS.update(gemini=gemini, ollama=lambda *a: {"message": {"content": GOOD}})
    try:
        return llm.chat("s", "u", Answer), sent, waits
    finally:
        llm.CHAIN, llm.ENV, llm.requests.post, llm.time.sleep = real[:4]
        llm.PROVIDERS.update(real[4])


def test_first_model_answers():
    body, sent, _ = run([Reply(200, GOOD)])
    assert body["model"] == "openai/x" and body["failed"] == [] and body["prompt_eval_count"] == 10
    assert sent[0]["response_format"]["json_schema"]["schema"]["additionalProperties"] is False


def test_short_rate_limit_is_waited_out_and_a_long_one_is_not():
    body, sent, waits = run([Reply(429, headers={"retry-after": "3"}), Reply(200, GOOD)])
    assert body["model"] == "openai/x" and waits == [3.0] and len(sent) == 2
    body, sent, waits = run([Reply(429, headers={"retry-after": "900"})])
    assert body["model"] == "local:1" and waits == [] and len(sent) == 1
    assert [f["model"] for f in body["failed"]] == ["openai/x", "gemini-x"]


def test_bad_json_is_retried_then_passed_on():
    bad = Reply(400, "json_validate_failed org_SECRET")
    body, sent, _ = run([bad, Reply(200, GOOD)])
    assert body["model"] == "openai/x" and [s["max_completion_tokens"] for s in sent] == [llm.MAX_OUTPUT, 3500]
    body, _, _ = run([bad, bad])
    assert body["model"] == "local:1"
    body, _, _ = run([Reply(200, '{"wrong": 1}')])
    assert body["failed"][0]["error"] == "answer does not fit the schema"
    body, _, _ = run([Reply(401, "org_SECRET")])
    assert body["failed"][0]["error"] == "HTTP 401" and "SECRET" not in json.dumps(body)


def test_missing_key_is_skipped_and_nothing_left_is_an_error():
    body, sent, _ = run([], keys={})
    assert body["model"] == "local:1" and sent == []
    try:
        run([], chain=("openai/x",), keys={})
    except RuntimeError as err:
        assert "no API key" in str(err)
    else:
        raise AssertionError("an empty chain must not return an answer")


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("ok", name)
