#!/usr/bin/env python3
"""Validate the Investigator v2 dataset against the schema v2.0 constraints. Usage: python validate_dataset.py [dataset_root]"""
import json, sys, os, datetime as dt, collections
root = sys.argv[1] if len(sys.argv)>1 else os.path.join(os.path.dirname(os.path.abspath(__file__)),"..")
L=lambda p:[json.loads(l) for l in open(os.path.join(root,p))]
J=lambda p:json.load(open(os.path.join(root,p)))
ev=L("seed/events.jsonl"); raw=L("raw_inputs/raw_inputs.jsonl")
acts={a["full_name"]:a for a in J("seed/actors.json")}; ids=J("seed/actor_identities.json")
prj={p["project_code"]:p for p in J("seed/projects.json")}; com=J("seed/commitments.json"); gt=J("evaluation/ground_truth.json")
ET={"PROMISE","BLOCKER","SCOPE_CHANGE","DECISION","STATUS_UPDATE","COMPLAINT","CHATTER"}; CH={"EMAIL","CHAT","TICKET","MEETING_NOTE"}
ROLES={"CLIENT","PM","TECH_LEAD","DEV","QA","STAKEHOLDER"}; PS={"ACTIVE","AT_RISK","ESCALATED","COMPLETED","ON_HOLD"}
CS={"PENDING","KEPT","BROKEN","DELAYED","CANCELLED"}
errs=[]
def ok(c,m):
    if not c: errs.append(m)
T=lambda s: dt.datetime.fromisoformat(s[:-1])
byf={e["fixture_id"]:e for e in ev}
ok(len(byf)==len(ev),"duplicate fixture_id")
k=collections.Counter((e["project_code"],e["source_channel"],e["external_event_id"]) for e in ev)
ok(all(v==1 for v in k.values()),"duplicate (project,channel,external_event_id)")
ok(all(a["role"] in ROLES for a in acts.values()),"bad actor role"); ok(all(p["status"] in PS for p in prj.values()),"bad project status")
hm={(i["channel"],i["external_handle"]):i["actor_full_name"] for i in ids}
ok(len(hm)==len(ids),"duplicate identity (channel,handle)")
ok(all(i["actor_full_name"] in acts and i["channel"] in CH for i in ids),"bad identity")
for e in ev:
    f=e["fixture_id"]
    ok(e["event_type"] in ET and e["source_channel"] in CH,f"{f} bad enum")
    ok(e["project_code"] in prj,f"{f} bad project")
    ok(e["is_noise"]==(e["event_type"]=="CHATTER"),f"{f} noise/type mismatch")
    ok(hm.get((e["source_channel"],e["actor_handle"]))==e["actor_full_name"],f"{f} identity does not resolve to actor")
    p=e["parent_fixture_id"]
    if p:
        ok(p in byf and byf[p]["project_code"]==e["project_code"],f"{f} bad/cross-project parent")
        ok(p in byf and byf[p]["occurred_at"]<=e["occurred_at"],f"{f} parent later than child")
    ok(bool(e["summary"]) and bool(e["raw_content"]),f"{f} empty summary/raw")
    xm=e["raw_payload"]["extraction_meta"]; ok(T(xm["extracted_at"])>=T(e["occurred_at"]),f"{f} extracted before occurred")
    ok(T(e["occurred_at"]).weekday()<5,f"{f} on weekend")
rk=collections.Counter((r["project_code"],r["source_channel"],r["external_event_id"],r["delivery_attempt"]) for r in raw)
ok(all(v==1 for v in rk.values()),"duplicate raw delivery row")
ok(all(r["fixture_id"] in byf for r in raw),"raw row without event")
for r in raw: ok(hm.get((r["source_channel"],r["actor_handle"]))==byf[r["fixture_id"]]["actor_full_name"],f"raw {r['fixture_id']} identity")
promises={e["fixture_id"] for e in ev if e["event_type"]=="PROMISE"}
ok(promises=={c["source_fixture_id"] for c in com},"PROMISE events != commitment sources")
for c in com:
    ok(c["status"] in CS,"bad commitment status"); ok(c["promised_by_full_name"] in acts and c["promised_to_full_name"] in acts,"bad commitment actor")
    s=byf[c["source_fixture_id"]]; ok(s["project_code"]==c["project_code"],"commitment project mismatch")
    r=c["resolution_fixture_id"]
    ok((r is None)==(c["status"]=="PENDING"),f"resolution presence vs status {c['source_fixture_id']}")
    if r: ok(byf[r]["occurred_at"]>=s["occurred_at"],"resolution before source")
for c in gt["cases"]:
    sub=[e for e in ev if e["project_code"]==c["project_code"]]
    n=[e["fixture_id"] for e in sub if e["is_noise"]]
    ok(set(n)==set(c["expected_noise_fixture_ids"]),f"{c['case_id']} gt noise mismatch")
    ok(0.70<=len(n)/len(sub)<=0.80,f"{c['case_id']} noise ratio {len(n)/len(sub):.3f}")
    ok(all(x in byf for x in c["key_evidence_fixture_ids"]+c["retrieval_expectations"]["must_retrieve_fixture_ids"]),"gt unknown id")
    ok(not set(c["retrieval_expectations"]["must_retrieve_fixture_ids"])&set(c["hard_negative_fixture_ids"]),"must_retrieve overlaps hard negatives")
    for ch in c["causal_chains_fixture_ids"]:
        for a,b in zip(ch,ch[1:]): ok(byf[a]["parent_fixture_id"]==b,f"{c['case_id']} causal chain broken {a}->{b}")
    print(c["case_id"],c["counts"])
print("events",len(ev),"raw rows",len(raw),"commitments",len(com))
print("FAILED:" if errs else "OK: all checks passed")
for x in errs[:40]: print(" -",x)
sys.exit(1 if errs else 0)
