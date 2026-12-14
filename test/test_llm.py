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


def run(replies, chain=("openai/x", "gemini-x", "openai/y"), keys=None):
    """replies: what Groq's HTTP calls return, in order. Gemini always fails here."""
    sent, waits = [], []
    real = llm.CHAIN, llm.ENV, llm.requests.post, llm.time.sleep, dict(llm.PROVIDERS)

    def gemini(*a):
        raise llm.ModelError("HTTP 503")

    def post(url, **kw):
        sent.append(kw["json"])
        reply = replies[len(sent) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    llm.CHAIN = list(chain)
    llm.ENV = {"groq_API_KEY": "k", "Gemini_API_KEY": "k"} if keys is None else keys
    llm.requests.post, llm.time.sleep = post, waits.append
    llm.PROVIDERS["gemini"] = gemini
    llm.COOLDOWN.clear()
    try:
        return llm.chat("s", "u", Answer), sent, waits
    finally:
        llm.CHAIN, llm.ENV, llm.requests.post, llm.time.sleep = real[:4]
        llm.PROVIDERS.update(real[4])


def test_first_model_answers():
    body, sent, _ = run([Reply(200, GOOD)])
    assert body["model"] == "openai/x" and body["failed"] == [] and body["prompt_eval_count"] == 10
    assert sent[0]["response_format"]["json_schema"]["schema"]["additionalProperties"] is False


def test_short_rate_limit_is_waited_out_and_a_long_one_rests_the_model():
    body, sent, waits = run([Reply(429, headers={"retry-after": "3"}), Reply(200, GOOD)])
    assert body["model"] == "openai/x" and waits == [3.0] and len(sent) == 2
    body, sent, waits = run([Reply(429, headers={"retry-after": "900"}), Reply(200, GOOD)])
    assert body["model"] == "openai/y" and waits == [] and len(sent) == 2
    assert [f["model"] for f in body["failed"]] == ["openai/x", "gemini-x"]
    try:
        llm.with_retry("openai/x", lambda: "asked")
    except llm.ModelError as err:
        assert "resting" in str(err)
    else:
        raise AssertionError("a rate-limited model was asked again before its time")
    llm.COOLDOWN.clear()
    assert llm.retry_delay({}, "... 'retryDelay': '23s' ...") == 23


def test_server_errors_are_retried_once_and_bad_requests_not_at_all():
    body, sent, waits = run([Reply(503), Reply(200, GOOD)])
    assert body["model"] == "openai/x" and waits == [llm.RETRY_PAUSE]
    body, sent, _ = run([llm.requests.Timeout(), llm.requests.Timeout(), Reply(200, GOOD)])
    assert body["model"] == "openai/y" and len(sent) == 3 and body["failed"][0]["error"] == "Timeout"
    body, sent, waits = run([Reply(401, "org_SECRET"), Reply(200, GOOD)])
    assert body["model"] == "openai/y" and waits == [] and len(sent) == 2
    assert body["failed"][0]["error"].startswith("HTTP 401") and "SECRET" not in json.dumps(body)


def test_bad_json_is_retried_then_passed_on():
    bad = Reply(400, "json_validate_failed org_SECRET")
    body, sent, _ = run([bad, Reply(200, GOOD)])
    assert body["model"] == "openai/x" and [s["max_completion_tokens"] for s in sent] == [llm.MAX_OUTPUT, 3500]
    body, _, _ = run([bad, bad, Reply(200, GOOD)])
    assert body["model"] == "openai/y"
    body, _, _ = run([Reply(200, '{"wrong": 1}'), Reply(200, GOOD)])
    assert body["failed"][0]["error"] == "answer does not fit the schema"


def test_missing_key_is_skipped_and_nothing_left_is_an_error():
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
