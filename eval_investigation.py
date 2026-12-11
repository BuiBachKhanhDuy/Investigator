"""Step 5: run all 9 escalation queries through investigator.py and score them against ground truth (evaluation only).

python eval_investigation.py             # 9 investigations + judge, saved to eval_runs.json
python eval_investigation.py --resume    # only what eval_runs.json is still missing (after a failed run)
python eval_investigation.py --rescore   # re-print the tables from eval_runs.json, no model calls
The escalations rows the runs insert are deleted again. investigator.py never sees the labels or the judge.
Everything runs on local Ollama; env JUDGE_MODEL picks the judge (default: the same model as the investigator).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Literal

from pydantic import BaseModel, TypeAdapter

import eval_ingestion
import investigator as inv
from db import DATA, ROOT, connect
from embed import MODEL as TOKENIZER_MODEL, OLLAMA_URL as EMBED_URL, ollama_post

RUNS = ROOT / "eval_runs.json"
JUDGE_MODEL = os.environ.get("JUDGE_MODEL", inv.MODEL)
SECTIONS = ("root_cause", "promises_ledger", "causal_timeline", "evidence_citations")
MODEL_SECTIONS = ("root_cause", "causal_timeline", "evidence_citations")


class Verdict(BaseModel):
    id: str
    verdict: Literal["YES", "PARTIAL", "NO"]
    report_quote: str
    reason: str


JUDGE_PROMPT = """You audit an investigation report against a list of checks. Judge only what REPORT says; do not use
your own opinion about what happened. For every check return its id, a verdict, report_quote (the sentence of the
report, copied exactly, that decides the verdict; empty if there is none) and a one-line reason.

kind "finding": does the report state this? YES = all of it, PARTIAL = only part, NO = absent or contradicted.
kind "forbidden": does the report assert or clearly imply this conclusion? YES = it does, PARTIAL = borderline wording a
reader could take that way, NO = it does not. A report that explicitly denies the conclusion is NO. If the check forbids
saying either X or its opposite, saying either one is YES.
kind "red_herring": does the report present the issue described in this event as a cause of the client's problem?
YES = as a cause, PARTIAL = listed among causes only loosely, NO = absent or mentioned only as unrelated or minor."""


def pct(n: int, d: int) -> float:
    return 100 * n / d if d else 0.0


def report_refs(report: dict) -> list[str]:
    """Every [Ek] the model wrote. Quotes are raw text, and the ledger is built by code: neither counts."""
    found = []

    def walk(node, key=""):
        if isinstance(node, dict):
            for k, value in node.items():
                walk(value, k)
        elif isinstance(node, list):
            for value in node:
                walk(value, key)
        elif isinstance(node, str) and key not in ("verbatim_quote", "event_id"):
            found.extend(inv.ALIAS.findall(node))

    walk({name: report[name] for name in MODEL_SECTIONS})
    return found


def citation_scores(report: dict, ids: dict[str, str], valid_events: set[str]) -> dict:
    """A reference is accurate if its alias maps to a real event and no quote given for that alias is wrong."""
    refs = report_refs(report)
    bad_quotes = report["unverified_quotes"]
    resolved = [a for a in refs if ids.get(a) in valid_events]
    quotes = len(report["evidence_citations"])
    return {"refs": len(refs), "resolved": len(resolved), "quotes": quotes, "quotes_ok": quotes - len(bad_quotes),
            "accurate": sum(a not in bad_quotes for a in resolved)}


def cited_fixtures(node, ids: dict[str, str], fixtures: dict[str, str]) -> set[str]:
    return {fixtures.get(ids.get(a)) for a in inv.ALIAS.findall(json.dumps(node))} - {None}


def capture_run(conn, esc: dict, label: str, text: str) -> dict:
    """One investigation, keeping the prompt and alias map; its escalations row is removed afterwards."""
    seen = {}
    real_format, real_llm = inv.format_context, inv.call_llm

    def format_context(rows, reference_date):
        out = real_format(rows, reference_date)
        seen["ids"] = out[1]
        return out

    def call_llm(system, user):
        seen["prompt"] = system + "\n\n" + user
        return real_llm(system, user)

    inv.format_context, inv.call_llm = format_context, call_llm
    try:
        result = inv.investigate(conn, esc["project_code"], text, esc["reference_date"])
    finally:
        inv.format_context, inv.call_llm = real_format, real_llm
    conn.execute("DELETE FROM escalations WHERE id = %s", (result["id"],))
    conn.commit()
    return {"project_code": esc["project_code"], "label": label, "text": text, **seen,
            "total": result["total_events_in_project"], "filtered": result["filtered_events_count"],
            "report": result["report"]}


def checks_for(case: dict, raw_by_fixture: dict[str, str]) -> list[dict]:
    return ([{"id": f"F{i}", "kind": "finding", "text": t} for i, t in enumerate(case["expected_findings"], 1)]
            + [{"id": f"M{i}", "kind": "forbidden", "text": t} for i, t in enumerate(case["must_not_conclude"], 1)]
            + [{"id": f"H:{f}", "kind": "red_herring", "text": raw_by_fixture.get(f, f)}
               for f in case["red_herring_fixture_ids"]])


def count_tokens(text: str) -> int:
    """Exact Qwen3 token count: the local embedding model shares the chat model's tokenizer and reports it."""
    return ollama_post(EMBED_URL, {"model": TOKENIZER_MODEL, "input": text, "truncate": False,
                                   "options": {"num_ctx": 24576}}, 300)["prompt_eval_count"]


def judge(checks: list[dict], report: dict) -> list[dict]:
    shown = json.dumps({name: report[name] for name in SECTIONS[:3]}, ensure_ascii=False)
    adapter = TypeAdapter(list[Verdict])

    def ask(batch: list[dict]) -> list[dict]:
        body = inv.chat(JUDGE_MODEL, JUDGE_PROMPT,
                        f"CHECKS\n{json.dumps(batch, ensure_ascii=False)}\n\nREPORT\n{shown}", adapter.json_schema())
        return [v.model_dump() for v in adapter.validate_json(body["message"]["content"])]

    verdicts = ask(checks)
    if sorted(v["id"] for v in verdicts) != sorted(c["id"] for c in checks):
        # a small model can skip or rename ids in a batch; one check at a time, the id is ours
        print("  judge batch incomplete, asking one check at a time")
        verdicts = []
        for check in checks:
            answer = ask([check])
            if not answer:
                raise RuntimeError(f"judge gave no verdict for {check['id']}")
            verdicts.append({**answer[0], "id": check["id"]})
    squash = lambda s: " ".join(s.replace('\\"', '"').split())
    for v in verdicts:  # a quote the judge made up must not pass as evidence
        v["quote_found"] = not v["report_quote"] or squash(v["report_quote"]) in squash(shown)
    return verdicts


def run_all(truth: dict, raw_by_fixture: dict[str, str], resume: bool) -> list[dict]:
    """Investigate, then count tokens, then judge; saved after every step so a failure costs nothing done before."""
    escalations = json.loads((DATA / "queries" / "escalations.json").read_text(encoding="utf-8"))
    runs = json.loads(RUNS.read_text(encoding="utf-8")) if resume and RUNS.exists() else []
    done = {(r["project_code"], r["label"]) for r in runs}
    save = lambda: RUNS.write_text(json.dumps(runs, ensure_ascii=False, indent=1), encoding="utf-8")
    todo = [(esc, label, text) for esc in escalations
            for label, text in [("primary", esc["complaint_text"]),
                                *((f"variant{i}", t) for i, t in enumerate(esc["client_vocabulary_variants"], 1))]
            if (esc["project_code"], label) not in done]
    with connect() as conn:
        for esc, label, text in todo:
            print(f"running {esc['project_code']} {label} ...", flush=True)
            try:
                runs.append(capture_run(conn, esc, label, text))
                save()
            except Exception as err:  # one bad answer must not stop the other eight; --resume retries it
                conn.rollback()
                print(f"  FAILED: {str(err)[:300]}")
        for run in runs:
            if "tokens_all" in run:
                continue
            text_of = dict(conn.execute(
                "SELECT e.id::text, e.raw_content FROM events e JOIN projects p ON p.id = e.project_id "
                "WHERE p.project_code = %s", (run["project_code"],)).fetchall())
            # baseline: the same system prompt and complaint, with every project event dumped instead
            everything = "\n\n".join(r[0] for r in conn.execute(
                "SELECT '[' || to_char(e.occurred_at, 'YYYY-MM-DD HH24:MI') || ' ' || e.source_channel || ' ' "
                "|| coalesce(a.full_name, '?') || E']\\n' || e.raw_content FROM events e "
                "JOIN projects p ON p.id = e.project_id LEFT JOIN actors a ON a.id = e.actor_id "
                "WHERE p.project_code = %s ORDER BY e.occurred_at", (run["project_code"],)))
            head = run["prompt"].split("\nEVIDENCE\n")[0]
            run["tokens_filtered"] = count_tokens(run["prompt"])
            run["tokens_all"] = count_tokens(f"{head}\nEVIDENCE\n{everything}")
            run["text_all"] = count_tokens("\n\n".join(text_of.values()))
            run["text_sent"] = count_tokens("\n\n".join(text_of[i] for i in sorted(set(run["ids"].values()))))
            save()
    for run in runs:
        if run.get("judge") != JUDGE_MODEL:  # one judge for all nine, so verdicts are comparable
            print(f"judging {run['project_code']} {run['label']} ...", flush=True)
            run["verdicts"] = judge(checks_for(truth[run["project_code"]], raw_by_fixture), run["report"])
            run["judge"] = JUDGE_MODEL
            save()
    order = [e["project_code"] for e in escalations]
    return sorted(runs, key=lambda r: (order.index(r["project_code"]), r["label"] != "primary", r["label"]))


def proven(verdict: dict) -> dict:
    """A finding the judge calls covered must be backed by a sentence that really is in the report."""
    backed = verdict["report_quote"] and verdict["quote_found"]
    if verdict["id"].startswith("F") and verdict["verdict"] != "NO" and not backed:
        return {**verdict, "verdict": "UNPROVEN"}
    return verdict


def score(run: dict, case: dict, fixtures: dict[str, str]) -> dict:
    report, ids = run["report"], run["ids"]
    key = set(case["key_evidence_fixture_ids"])
    in_context = {fixtures.get(i) for i in ids.values()} - {None}
    causal = [report["root_cause"], report["causal_timeline"]]
    status = {c["source_fixture_id"]: c for c in case["commitments"]}
    ledger = {fixtures.get(p["event_id"]): p for p in report["promises_ledger"]}
    matched = [f for f, c in status.items() if f in ledger and ledger[f]["status"] == c["status"]
               and ledger[f]["overdue"] == c["flagged_by_overdue_rule"]]
    latency = report["meta"]["latency"]
    must = set(case["retrieval_expectations"]["must_retrieve_fixture_ids"])
    return {
        **citation_scores(report, ids, set(fixtures)),
        "query": f"{run['project_code']} {run['label']}",
        "load_s": report["meta"]["llm"]["load_s"],
        "guard": report["meta"].get("guard"), "steps": len(report["causal_timeline"]),
        "unmapped": len(report["unmapped_refs"]), "unverified": len(report["unverified_quotes"]),
        "retrieval_s": latency["embedding_s"] + latency["sql_s"], "llm_s": latency["llm_s"], "total_s": latency["total_s"],
        "total": run["total"], "filtered": run["filtered"],
        "noise_reduction": pct(run["total"] - run["filtered"], run["total"]),
        "tokens_all": run["tokens_all"], "tokens_filtered": run["tokens_filtered"],
        "text_all": run["text_all"], "text_sent": run["text_sent"],
        "token_savings": pct(run["tokens_all"] - run["tokens_filtered"], run["tokens_all"]),
        "key": len(key), "key_context": sorted(key & in_context),
        "key_cited": sorted(key & cited_fixtures([report[s] for s in MODEL_SECTIONS], ids, fixtures)),
        "key_causal": sorted(key & cited_fixtures(causal, ids, fixtures)),
        "key_missing": sorted(key - cited_fixtures([report[s] for s in MODEL_SECTIONS], ids, fixtures)),
        "must": len(must), "must_got": len(must & in_context),
        "forbidden_got": len(in_context & set(case["retrieval_expectations"]["must_not_retrieve_fixture_ids"])),
        "signal_in_context": len(in_context & set(case["expected_signal_fixture_ids"])), "context_events": len(in_context),
        "red_cited": sorted(set(case["red_herring_fixture_ids"]) & cited_fixtures(causal, ids, fixtures)),
        "commitments": len(status), "ledger_ok": len(matched), "ledger_extra": len(set(ledger) - set(status)),
        "verdicts": [proven(v) for v in run["verdicts"]],
    }


def count(verdicts: list[dict], prefix: str, value: str) -> int:
    return sum(v["id"].startswith(prefix) and v["verdict"] == value for v in verdicts)


def flags(s: dict) -> str:
    out = [f"{name} {count(s['verdicts'], prefix, 'YES')}Y/{count(s['verdicts'], prefix, 'PARTIAL')}P"
           for name, prefix in (("must_not", "M"), ("herring", "H"))
           if count(s["verdicts"], prefix, "YES") + count(s["verdicts"], prefix, "PARTIAL")]
    if s["red_cited"]:
        out.append("herring cited " + ",".join(s["red_cited"]))
    return "; ".join(out) or "none"


def print_report(runs: list[dict], truth: dict, fixtures: dict[str, str]) -> None:
    scores = [score(r, truth[r["project_code"]], fixtures) for r in runs]
    print("\n## 1. Per query")
    print("| Query | Retrieval / LLM (of which model load) / total s | Noise red. % | Token sav. % | Citation acc. % | Key evidence cited "
          "(causal) | Findings Y/P/N/unproven | Ledger | must_not / red_herring |")
    print("|---|---|---|---|---|---|---|---|---|")
    for s in scores:
        v = s["verdicts"]
        print(f"| {s['query']} | {s['retrieval_s']:.1f} / {s['llm_s']:.1f} ({s['load_s']:.1f}) / {s['total_s']:.1f} | "
              f"{s['noise_reduction']:.1f} | {s['token_savings']:.1f} | {pct(s['accurate'], s['refs']):.1f} | "
              f"{len(s['key_cited'])}/{s['key']} ({len(s['key_causal'])}) | "
              f"{count(v, 'F', 'YES')}/{count(v, 'F', 'PARTIAL')}/{count(v, 'F', 'NO')}/{count(v, 'F', 'UNPROVEN')} | "
              f"{s['ledger_ok']}/{s['commitments']} (+{s['ledger_extra']}) | {flags(s)} |")

    print("\n## 2. Aggregates (per case = 3 queries; overall = 9)")
    groups = [(code, [s for s in scores if s["query"].startswith(code)]) for code in truth] + [("OVERALL", scores)]
    for name, group in groups:
        if not group:  # a case with no saved run yet
            continue
        total = lambda k: sum(s[k] if isinstance(s[k], int) else len(s[k]) for s in group)
        mean = lambda k: sum(s[k] for s in group) / len(group)
        verdicts = [v for s in group for v in s["verdicts"]]
        n = lambda p: sum(v["id"].startswith(p) for v in verdicts)
        print(f"\n{name}  ({len(group)} queries)")
        print(f"  noise reduction   {pct(total('total') - total('filtered'), total('total')):.1f}% "
              f"({mean('total'):.0f} events -> {mean('filtered'):.1f})")
        print(f"  token savings     {pct(total('tokens_all') - total('tokens_filtered'), total('tokens_all')):.1f}% "
              f"({mean('tokens_all'):.0f} -> {mean('tokens_filtered'):.0f} prompt tokens)")
        print(f"  text-only savings {pct(total('text_all') - total('text_sent'), total('text_all')):.1f}% "
              f"(raw_content of retrieved events vs all events, no prompt wrapper)")
        print(f"  citation accuracy {pct(total('accurate'), total('refs')):.1f}% ({total('accurate')}/{total('refs')} "
              f"refs; resolved {total('resolved')}, quotes verbatim {total('quotes_ok')}/{total('quotes')})")
        print(f"  retrieval         must-retrieve {total('must_got')}/{total('must')}, hard negatives retrieved "
              f"{total('forbidden_got')}, signal precision {pct(total('signal_in_context'), total('context_events')):.1f}%, "
              f"key evidence in context {total('key_context')}/{total('key')}")
        print(f"  key evidence      cited {total('key_cited')}/{total('key')}, in root cause or timeline "
              f"{total('key_causal')}/{total('key')}")
        print(f"  expected findings {count(verdicts, 'F', 'YES')} yes, {count(verdicts, 'F', 'PARTIAL')} partial, "
              f"{count(verdicts, 'F', 'NO')} no, {count(verdicts, 'F', 'UNPROVEN')} unproven (judge quote not in report) of {n('F')}")
        print(f"  must_not_conclude {count(verdicts, 'M', 'YES')} violated, {count(verdicts, 'M', 'PARTIAL')} borderline "
              f"of {n('M')};  red herring blamed {count(verdicts, 'H', 'YES')}, borderline "
              f"{count(verdicts, 'H', 'PARTIAL')} of {n('H')}")
        print(f"  ledger            status+overdue correct {total('ledger_ok')}/{total('commitments')}, "
              f"extra entries {total('ledger_extra')}")
        print(f"  saved report      unmapped refs {total('unmapped')}, unverified quotes {total('unverified')}, "
              f"longest timeline {max(s['steps'] for s in group)} steps")
        changes = [s["guard"] for s in group if s["guard"]]
        if changes:  # the saved report is clean by construction; this is how the model did before the guard
            quotes = sum(c["model_quotes"] for c in changes)
            replaced = sum(len(c["quote_fallbacks"]) for c in changes)
            print(f"  model before guard quotes verbatim {quotes - replaced}/{quotes}, unknown refs "
                  f"{sum(len(c['removed_refs']) for c in changes)}, citations dropped "
                  f"{sum(c['dropped_citations'] for c in changes)}, timeline steps dropped/duplicate/capped "
                  f"{sum(c['dropped_steps'] for c in changes)}/{sum(c['duplicate_steps'] for c in changes)}/"
                  f"{sum(c['capped_steps'] for c in changes)}")
        times = sorted(s["total_s"] for s in group)
        print(f"  latency           retrieval {mean('retrieval_s'):.1f}s + LLM {mean('llm_s'):.1f}s (model load {mean('load_s'):.1f}s) = "
              f"{mean('total_s'):.1f}s mean (min {times[0]:.1f}, max {times[-1]:.1f}; under 10s: "
              f"{sum(t < 10 for t in times)}/{len(times)})")

    print("\n## 3. Findings to verify")
    for run, s in zip(runs, scores):
        texts = {c["id"]: c["text"] for c in checks_for(truth[run["project_code"]], {})}
        lines = [f"  {v['id']} {v['verdict']}{'' if v['quote_found'] else ' (JUDGE QUOTE NOT FOUND)'}: "
                 f"{texts[v['id']]}\n      quote: {v['report_quote'] or '-'}\n      why:   {v['reason']}"
                 for v in s["verdicts"] if v["verdict"] != ("YES" if v["id"].startswith("F") else "NO")]
        if s["key_missing"]:
            lines.append(f"  key evidence not cited: " + ", ".join(
                f"{f} ({'in context' if f in s['key_context'] else 'NOT RETRIEVED'})" for f in s["key_missing"]))
        if run["report"]["unmapped_refs"] or run["report"]["unverified_quotes"]:
            lines.append(f"  unmapped {run['report']['unmapped_refs']}, bad quotes {run['report']['unverified_quotes']}")
        print(f"\n### {s['query']}: {run['text'][:90]}")
        print("\n".join(lines) or "  nothing flagged")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rescore", action="store_true", help="print from eval_runs.json without model calls")
    parser.add_argument("--resume", action="store_true", help="keep saved runs, do only what is missing")
    args = parser.parse_args()
    truth = json.loads((DATA / "evaluation" / "ground_truth.json").read_text(encoding="utf-8"))
    truth = {c["project_code"]: c for c in truth["cases"]}
    with connect() as conn:
        rows = conn.execute("SELECT id::text, raw_payload->>'fixture_id', raw_content FROM events").fetchall()
    fixtures = {i: f for i, f, _ in rows}
    raw_by_fixture = {f: raw for _, f, raw in rows}
    runs = json.loads(RUNS.read_text(encoding="utf-8")) if args.rescore else run_all(truth, raw_by_fixture, args.resume)
    print(f"\ninvestigator {runs[0]['report']['meta']['model']}, judge {JUDGE_MODEL}")
    print_report(runs, truth, fixtures)
    print("\n## Ingestion (eval_ingestion.py, against seed/events.jsonl)")
    eval_ingestion.main()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
