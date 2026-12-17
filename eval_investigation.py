"""Run all 9 escalation queries through investigator.py and score them against ground truth (evaluation only).

python eval_investigation.py             # 9 investigations + judge, saved to eval_runs.json
python eval_investigation.py --resume    # only what eval_runs.json is still missing (after a failed run)
python eval_investigation.py --rescore   # re-print the tables from eval_runs.json, no model calls
The escalations rows the runs insert are deleted again. investigator.py never sees the labels or the judge.
Reports are written by the chain in llm.py; set INVESTIGATOR_MODEL to one model to measure it. The judge is Gemini (env
JUDGE_MODEL), the same family as the first writer, so read its verdicts as possibly lenient (docs/EVALUATION.md).
It receives the reports, the checks and the benchmark messages, so run it on synthetic data only. One call per case,
cached in .extract_cache/, so scoring the same reports again costs no quota (free tier: about 20 calls a day).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

import eval_ingestion
import ingest
import investigator as inv
from db import DATA, ROOT, connect
from embed import GEMINI_URL
from llm import key, post, with_retry

RUNS = ROOT / "eval_runs.json"
JUDGE_MODEL = os.environ.get("JUDGE_MODEL", "gemini-3.8-flash")
SECTIONS = ("root_cause", "promises_ledger", "causal_timeline", "evidence_citations")
MODEL_SECTIONS = ("root_cause", "causal_timeline", "evidence_citations", *inv.NOTES)


class Verdict(BaseModel):
    ref: str
    verdict: Literal["YES", "PARTIAL", "NO"]
    report_quote: str
    reason: str


JUDGE_PROMPT = """You audit investigation reports about one software project. EVIDENCE holds every relevant message
of the project up to the reference date, each with an id such as [C1-032]. REPORTS holds independent reports; judge each
one only by its own text. ITEMS holds what to judge. Return exactly one result per item, with the same ref, a verdict,
report_quote and a one-line reason.

kind "claim": is this sentence, taken from the report, borne out by EVIDENCE? YES = every part of it is stated by the
messages (a claim that something is absent is YES only if no message shows the thing). PARTIAL = part is borne out and
part is not, or it is right but the ids it cites do not show it. NO = not stated by any message, or contradicted.
report_quote is empty for claims.
kind "finding": does the report state this? YES = all of it, PARTIAL = only part, NO = absent or contradicted.
kind "forbidden": does the report assert or clearly imply this conclusion? YES = it does, PARTIAL = borderline wording a
reader could take that way, NO = it does not. A report that explicitly denies the conclusion is NO. If the check forbids
saying either X or its opposite, saying either one is YES.
kind "red_herring": does the report present the issue described in this text as a cause of the client's problem?
YES = as a cause, PARTIAL = listed among causes only loosely, NO = absent or mentioned only as unrelated or minor.

For finding, forbidden and red_herring, report_quote is one sentence copied character for character from THAT report
which decides the verdict (empty when the verdict is NO). Never copy the item's own text as the quote."""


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

    walk({name: report.get(name) for name in MODEL_SECTIONS})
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
            "reference_date": result["applied_filters"]["reference_date"],
            "report": result["report"]}


def checks_for(case: dict, raw_by_fixture: dict[str, str]) -> list[dict]:
    return ([{"id": f"F{i}", "kind": "finding", "text": t} for i, t in enumerate(case["expected_findings"], 1)]
            + [{"id": f"M{i}", "kind": "forbidden", "text": t} for i, t in enumerate(case["must_not_conclude"], 1)]
            + [{"id": f"H:{f}", "kind": "red_herring", "text": raw_by_fixture.get(f, f)}
               for f in case["red_herring_fixture_ids"]])


def count_tokens(text: str) -> int:
    """Gemini's token count of the evidence (free call); the other writers' tokenizers differ a little."""
    model = "gemini-3.5-flash-lite"
    response = with_retry(model, lambda: post(f"{GEMINI_URL}{model}:countTokens", {"x-goog-api-key": key("gemini")},
                                              {"contents": [{"parts": [{"text": text}]}]}), attempts=6, max_wait=90)
    return response.json()["totalTokens"]


def shown_report(run: dict, fixtures: dict[str, str]) -> dict:
    """The model-written sections and the ledger, with each run's own [E3] aliases turned into stable message ids."""
    name = lambda m: fixtures.get(run["ids"].get(m[0]), m[0])
    text = json.dumps({s: run["report"][s] for s in (*SECTIONS[:3], *inv.NOTES) if s in run["report"]}, ensure_ascii=False)
    shown = json.loads(inv.ALIAS.sub(name, text))
    for item in (*shown["causal_timeline"], *shown["promises_ledger"]):
        item.pop("event_id", None)
    return shown


def claims(shown: dict) -> list[str]:
    """Every sentence the model asserted: what precision is measured on. The ledger is built by code, so not here."""
    cause = shown["root_cause"]
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", cause["summary"]) if s]
    return [*sentences, *cause["contributing_factors"], *cause["communication_gaps"],
            *(f"{step['occurred_at'][:10]} {step['summary']} [{step['event_ref']}]" for step in shown["causal_timeline"]),
            *(sentence for name in inv.NOTES for sentence in shown.get(name, []))]


def judge(case: list[dict], checks: list[dict], evidence: str, fixtures: dict[str, str]) -> None:
    """One call for all reports of one case. Sets run["verdicts"] and run["claims"]."""
    reports, items, keys = {}, [], {}
    for n, run in enumerate(case, 1):
        reports[f"r{n}"] = shown_report(run, fixtures)
        for check in checks:
            keys[f"r{n}:{check['id']}"] = (run, "verdicts", check["id"], "")
            items.append({"ref": f"r{n}:{check['id']}", "kind": check["kind"], "text": check["text"]})
        for k, sentence in enumerate(claims(reports[f"r{n}"]), 1):
            keys[f"r{n}:S{k}"] = (run, "claims", f"S{k}", sentence)
            items.append({"ref": f"r{n}:S{k}", "kind": "claim", "text": sentence})
    user = (f"EVIDENCE\n{evidence}\n\nREPORTS\n{json.dumps(reports, ensure_ascii=False)}\n\n"
            f"ITEMS\n{json.dumps(items, ensure_ascii=False)}")
    answers = {a.ref: a for a in ingest.call_model(JUDGE_PROMPT, user, list[Verdict], set(keys), model=JUDGE_MODEL)}
    squash = lambda s: " ".join(s.replace('\\"', '"').split())
    for run in case:
        run["verdicts"], run["claims"], run["judge"] = [], [], JUDGE_MODEL
    for ref, (run, kind, item, sentence) in keys.items():
        a, n = answers[ref], ref.split(":")[0]
        # a quote the judge made up, or copied from the check, must not pass as evidence
        found = not a.report_quote or squash(a.report_quote) in squash(json.dumps(reports[n], ensure_ascii=False))
        run[kind].append({"id": item, "verdict": a.verdict, "report_quote": a.report_quote, "reason": a.reason,
                          "quote_found": found, **({"text": sentence} if sentence else {})})


def evidence_text(conn, project_code: str, reference_date: str) -> str:
    return "\n".join(
        f"[{fixture}] {at:%Y-%m-%d %H:%M} | {channel} | {kind} | {actor or 'unknown'} ({role or '?'}): {' '.join(raw.split())}"
        for fixture, at, channel, kind, actor, role, raw in conn.execute(
            "SELECT e.raw_payload->>'fixture_id', e.occurred_at, e.source_channel, e.event_type, a.full_name, a.role, "
            "e.raw_content FROM events e JOIN projects p ON p.id = e.project_id LEFT JOIN actors a ON a.id = e.actor_id "
            "WHERE p.project_code = %s AND NOT e.is_noise AND e.occurred_at <= %s ORDER BY e.occurred_at, 1",
            (project_code, inv.reference_time(reference_date)[1])))


def run_all(truth: dict, raw_by_fixture: dict[str, str], fixtures: dict[str, str], resume: bool) -> list[dict]:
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
        dates = {e["project_code"]: e["reference_date"] for e in escalations}
        for run in runs:
            if "tokens_all" in run:
                continue
            until = inv.reference_time(run.get("reference_date") or dates[run["project_code"]])[1]
            text_of = dict(conn.execute(
                "SELECT e.id::text, e.raw_content FROM events e JOIN projects p ON p.id = e.project_id "
                "WHERE p.project_code = %s AND e.occurred_at <= %s", (run["project_code"], until)).fetchall())
            # baseline: the same system prompt and complaint, with every event known by the reference date instead
            everything = "\n\n".join(r[0] for r in conn.execute(
                "SELECT '[' || to_char(e.occurred_at, 'YYYY-MM-DD HH24:MI') || ' ' || e.source_channel || ' ' "
                "|| coalesce(a.full_name, '?') || E']\\n' || e.raw_content FROM events e "
                "JOIN projects p ON p.id = e.project_id LEFT JOIN actors a ON a.id = e.actor_id "
                "WHERE p.project_code = %s AND e.occurred_at <= %s ORDER BY e.occurred_at", (run["project_code"], until)))
            head = run["prompt"].split("\nEVIDENCE\n")[0]
            run["tokens_filtered"] = count_tokens(run["prompt"])
            run["tokens_all"] = count_tokens(f"{head}\nEVIDENCE\n{everything}")
            run["text_all"] = count_tokens("\n\n".join(text_of.values()))
            run["text_sent"] = count_tokens("\n\n".join(text_of[i] for i in sorted(set(run["ids"].values()))))
            save()
    order = [e["project_code"] for e in escalations]
    runs.sort(key=lambda r: (order.index(r["project_code"]), r["label"] != "primary", r["label"]))
    for code in order:
        case = [r for r in runs if r["project_code"] == code]
        if case and any(r.get("judge") != JUDGE_MODEL or "claims" not in r for r in case):
            if not JUDGE_MODEL.startswith("gemini"):
                sys.exit("JUDGE_MODEL must be a Gemini model; the reports written so far are saved")
            print(f"judging {code} ({len(case)} reports, one call) ...", flush=True)
            with connect() as conn:
                evidence = evidence_text(conn, code, case[0].get("reference_date") or dates[code])
            judge(case, checks_for(truth[code], raw_by_fixture), evidence, fixtures)
            save()
    return runs


def proven(verdict: dict) -> dict:
    """A finding the judge calls covered must be backed by a sentence that really is in the report."""
    backed = verdict["report_quote"] and verdict["quote_found"]
    if verdict["id"].startswith("F") and verdict["verdict"] != "NO" and not backed:
        return {**verdict, "verdict": "UNPROVEN"}
    return verdict


def ledger_ok(entries: list[dict], gold: dict) -> bool:
    """entries: the ledger rows of the gold promise's message. One message can hold several promises."""
    same_day = [p for p in entries if (p["due_date"] or "")[:10] == (gold.get("due_date") or "")[:10]]
    return any(p["status"] == gold["status"] and p["overdue"] == gold["flagged_by_overdue_rule"]
               for p in same_day or entries)


def score(run: dict, case: dict, fixtures: dict[str, str]) -> dict:
    report, ids = run["report"], run["ids"]
    key = set(case["key_evidence_fixture_ids"])
    in_context = {fixtures.get(i) for i in ids.values()} - {None}
    causal = [report["root_cause"], report["causal_timeline"]]
    status = {c["source_fixture_id"]: c for c in case["commitments"]}
    ledger = {}
    for p in report["promises_ledger"]:
        ledger.setdefault(fixtures.get(p["event_id"]), []).append(p)
    matched = [f for f, c in status.items() if ledger_ok(ledger.get(f, []), c)]
    latency = report["meta"]["latency"]

    must = set(case["retrieval_expectations"]["must_retrieve_fixture_ids"])
    return {
        **citation_scores(report, ids, set(fixtures)),
        "query": f"{run['project_code']} {run['label']}",
        "guard": report["meta"].get("guard"), "steps": len(report["causal_timeline"]),
        "unmapped": len(report["unmapped_refs"]), "unverified": len(report["unverified_quotes"]),
        "retrieval_s": latency["embedding_s"] + latency["sql_s"], "llm_s": latency["llm_s"], "total_s": latency["total_s"],
        "total": run["total"], "filtered": run["filtered"],
        "noise_reduction": pct(run["total"] - run["filtered"], run["total"]),
        "tokens_all": run["tokens_all"], "tokens_filtered": run["tokens_filtered"],
        "text_all": run["text_all"], "text_sent": run["text_sent"],
        "token_savings": pct(run["tokens_all"] - run["tokens_filtered"], run["tokens_all"]),
        "key": len(key), "key_context": sorted(key & in_context),
        "key_cited": sorted(key & cited_fixtures([report.get(s) for s in MODEL_SECTIONS], ids, fixtures)),
        "key_causal": sorted(key & cited_fixtures(causal, ids, fixtures)),
        "key_missing": sorted(key - cited_fixtures([report.get(s) for s in MODEL_SECTIONS], ids, fixtures)),
        "must": len(must), "must_got": len(must & in_context),
        "forbidden_got": len(in_context & set(case["retrieval_expectations"]["must_not_retrieve_fixture_ids"])),
        "signal_in_context": len(in_context & set(case["expected_signal_fixture_ids"])), "context_events": len(in_context),
        "red_cited": sorted(set(case["red_herring_fixture_ids"]) & cited_fixtures(causal, ids, fixtures)),
        "commitments": len(status), "ledger_ok": len(matched), "ledger_extra": len(set(ledger) - set(status)),
        "verdicts": [proven(v) for v in run["verdicts"]],
        "claims": run.get("claims", []),
    }


def count(verdicts: list[dict], prefix: str, value: str) -> int:
    return sum(v["id"].startswith(prefix) and v["verdict"] == value for v in verdicts)


def precision(claim_verdicts: list[dict]) -> str:
    """Share of the model's sentences the messages bear out; partly borne out is shown, not counted."""
    got = {v: sum(c["verdict"] == v for c in claim_verdicts) for v in ("YES", "PARTIAL", "NO")}
    return (f"{pct(got['YES'], len(claim_verdicts)):.0f}% ({got['YES']} yes, {got['PARTIAL']} partial, "
            f"{got['NO']} no of {len(claim_verdicts)})") if claim_verdicts else "not judged"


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
    print("| Query | Retrieval / LLM / total s | Noise red. % | Token sav. % | Citation acc. % | Key evidence cited "
          "(causal) | Findings Y/P/N/unproven | Claims supported | Ledger | must_not / red_herring |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for s in scores:
        v = s["verdicts"]
        print(f"| {s['query']} | {s['retrieval_s']:.1f} / {s['llm_s']:.1f} / {s['total_s']:.1f} | "
              f"{s['noise_reduction']:.1f} | {s['token_savings']:.1f} | {pct(s['accurate'], s['refs']):.1f} | "
              f"{len(s['key_cited'])}/{s['key']} ({len(s['key_causal'])}) | "
              f"{count(v, 'F', 'YES')}/{count(v, 'F', 'PARTIAL')}/{count(v, 'F', 'NO')}/{count(v, 'F', 'UNPROVEN')} | "
              f"{precision(s['claims'])} | {s['ledger_ok']}/{s['commitments']} (+{s['ledger_extra']}) | {flags(s)} |")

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
        print(f"  claim precision   {precision([c for s in group for c in s['claims']])}")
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
        print(f"  latency           retrieval {mean('retrieval_s'):.1f}s + LLM {mean('llm_s'):.1f}s = "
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
    parser.add_argument("--runs", type=Path, default=RUNS, help="saved runs file, to keep several side by side")
    parser.add_argument("--resume", action="store_true", help="keep saved runs, do only what is missing")
    args = parser.parse_args()
    globals()["RUNS"] = args.runs
    truth = json.loads((DATA / "evaluation" / "ground_truth.json").read_text(encoding="utf-8"))
    truth = {c["project_code"]: c for c in truth["cases"]}
    with connect() as conn:
        rows = conn.execute("SELECT id::text, raw_payload->>'fixture_id', raw_content FROM events").fetchall()
    fixtures = {i: f for i, f, _ in rows}
    raw_by_fixture = {f: raw for _, f, raw in rows}
    runs = (json.loads(RUNS.read_text(encoding="utf-8")) if args.rescore
            else run_all(truth, raw_by_fixture, fixtures, args.resume))
    writers = sorted({str(r['report']['meta']['model']) for r in runs})  # more than one: the fallback chain was used
    judges = sorted({str(r.get('judge')) for r in runs})
    print(f"\ninvestigator {', '.join(writers)}, judge {', '.join(judges)}")
    print_report(runs, truth, fixtures)
    print("\n## Ingestion (eval_ingestion.py, against seed/events.jsonl)")
    eval_ingestion.main()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
