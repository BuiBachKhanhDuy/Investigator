# The Investigator

**Turn a customer escalation into an evidence-backed investigation in minutes, not days.**

The Investigator reads the scattered history of a customer project (emails, chats, tickets, meeting notes), throws away the noise, and tells your Customer Success team what happened, who promised what, what went wrong and what is still open. Every statement links back to the original message.

---

## 1. What it is

When a client escalates ("you missed the deadline and nobody told us"), a Customer Success Manager (CSM) normally has to:

1. dig through inboxes, Slack, Jira and meeting notes,
2. rebuild the timeline by hand,
3. work out who promised what, and which promises were broken,
4. write a response that must not be wrong, because the client will check it.

That takes **days**. The Investigator does the heavy lifting in **one run** and keeps the human in charge of the conclusion.

It is **not a chatbot over documents**. It is an investigation workspace built on three principles:

| Principle | Meaning |
|---|---|
| **Visibility** | One place for all channels: timeline, commitments, open issues. |
| **Traceability** | Every finding carries a citation `[E7]` that opens the verbatim original message. |
| **Actionability** | The output is a structured report with next actions, not a wall of prose. |

## 2. What it does for the business

| Business pain | What the Investigator changes |
|---|---|
| Escalation response takes days | A cited report in a single run (see measured numbers in section 6). |
| Information is split across tools | One timeline across email, chat, ticket and meeting notes. |
| "Who promised this?" is argued from memory | A promises ledger built from recorded commitments: kept, broken, delayed, overdue. |
| Replies to angry clients contain errors | Every claim is verifiable against the raw source before you send anything. |
| Internal risks never reached the client | The report flags communication gaps ("no evidence shows the revised estimate was shared"). |
| Blame games | The system is forbidden from inferring fault or intent without direct evidence. |
| Knowledge lost when staff leave | Ownership and handover gaps surface as findings. |

**Who uses it:** Customer Success Managers, account managers, delivery leads, and executives preparing for an escalation call.

## 3. The demo stories (three real-world patterns)

The product ships with a synthetic benchmark: **3 projects, 21 people, 448 events, 483 raw deliveries, 13 commitments**. About 75% of events are deliberate noise, including 21 "hard negatives" per project that reuse the incident's vocabulary ("refund", "503", "handover") but are unrelated. Each story is a different kind of escalation.

### Story 1: INV-001, the missed deadline (Finora, Payment Reconciliation Dashboard)
**Client complaint:** "UAT was due 4 December, a revised timeline never arrived, 9 December was missed, and we were told 'all green' on 1 December."

**What the evidence shows:**
- 5 Nov: the client confirmed refunds are **excluded** (AC-7). The team built exactly that.
- 25 Nov: the client reversed it: refunds must now be **netted**.
- 26-27 Nov: the team estimated 6-8 extra dev days internally, but **never shared the impact with the client**.
- 1 Dec: "all green" was sent although the internal estimate said otherwise. The revised timeline promised for 4 Dec was never sent.

**Lesson:** the team did not misunderstand the requirement. The failure was a **communication gap after a scope change**. A good report must not blame the original build.

### Story 2: INV-002, third-party outage (PayNova, Payment Gateway Integration)
**Client complaint:** "The 27 Nov demo didn't happen, two more commitments were missed, and we learned about the outage from our own QA."

**What the evidence shows:**
- From 19 Nov the provider's sandbox returned 503s and timeouts.
- The team first suspected its own signing code, then **disproved it** with a plain provider-sample request that also failed.
- The provider confirmed the disruption on 20 Nov. No client update was sent between 19 and 24 Nov.

**Lesson:** the system must **not conclude production was affected** (the evidence only covers sandbox), and must not blame an internal defect that was already ruled out.

### Story 3: INV-003, the departed engineer (Northstar, Enterprise CRM Migration)
**Client complaint:** "Mark left without documentation. Did he delete the material?"

**What the evidence shows:**
- The mapping document was an unpublished draft in his personal Confluence space.
- The decision log sat on a laptop that was returned and reimaged.
- The integration account's vault entry stayed in his name.
- His handover commitment (due 27 Nov) was never completed.

**Lesson:** this is a **handover and ownership gap**, not deletion. The system must say "no evidence shows intentional deletion" rather than give the client the accusation it asked for.

## 4. How it works, step by step

```
Raw channels ──► 1 Ingest ──► 2 Store ──► 3 Filter & retrieve ──► 4 Investigate ──► 5 Guard ──► 6 Report/UI
```

**Step 1. Ingest (4 channel extractors).** Emails, Slack-style chats, Jira-style tickets and meeting notes are parsed into one event format: time, actor, type, summary, tags, and the **verbatim original text**. Duplicate webhook deliveries are dropped (idempotent upsert), and chat messages split in two are merged. A local LLM does the extraction, and results are cached.

**Step 2. Resolve identities and store.** One person may appear as a corporate email, two Slack handles, a Jira ID and a personal address after leaving. All map to one canonical actor. Everything is stored in PostgreSQL (with `pgvector` for embeddings and `JSONB` for raw payloads). Promises become rows in a `commitments` table with due dates.

**Step 3. Filter the noise.** The escalation text is turned into tags and an embedding. A single SQL query (`investigate_cte.sql`) then:
1. removes noise events,
2. runs hybrid search (vector similarity, tags, critical event types),
3. walks the parent-event chain (`WITH RECURSIVE`, up to 10 hops) so upstream causes are included,
4. detects silence gaps of more than 48 or 72 hours,
5. attaches the commitments (kept, broken, delayed, or pending and overdue).

Result: **about 35 clean, ordered events out of about 150**.

**Step 4. Investigate.** The model gets only those events, labelled `[E1]..[En]`, under a strict "closed world" prompt:
- use only the evidence shown,
- treat the complaint as a claim to check, not a fact,
- never infer blame, motive or intent,
- separate sandbox from production, and main causes from side issues,
- call out what was *not* communicated.

The output is a structured report: **Root Cause, Causal Timeline, Evidence Citations, Issues, Next Actions, Missing Information**.

**Step 5. Guard (anti-hallucination).** Before anything is saved:
- every `[Ek]` is mapped back to a real event ID, and invalid ones are rejected;
- every quoted passage is checked to appear **character for character** in the raw source;
- the **promises ledger is built from the database, not from the model**, so the model cannot declare something "done";
- a promise past its deadline is not assumed complete or broken. The recorded status wins.

**Step 6. Report and UI.** The web console offers:
- project dashboard with search and filters,
- overview with metrics (events, commitments, unresolved issues, overdue),
- timeline with an evidence drawer showing the original message,
- commitments and issues tracker, with workflow updates,
- the full report, **exportable as Markdown**,
- *Ask Investigator*: follow-up questions that must cite evidence,
- stage-by-stage progress while an investigation runs.

## 5. How a client uses it

**Run it** (local, no cloud dependency):
```
pip install -r requirements.txt
ollama serve            # local models: qwen3:4b for reasoning, an embedding model
python app.py           # open http://127.0.0.1:8000
```

**Typical flow for a CSM**
1. Open the dashboard, select the escalated project.
2. Paste the client's complaint, or pick the stored one, and press *Investigate*.
3. Read the root cause and promises ledger. Click any `[E#]` to see the original message.
4. Check the *Missing information* and *Communication gaps* sections.
5. Ask follow-up questions in *Ask Investigator*.
6. Export the report and use the verified facts in your reply to the client.

**Privacy.** The default setup runs fully on a local model. Client communications never leave your machine or network.

## 6. Measured results

Run on all three stories with the primary complaint plus two rephrased client-vocabulary variants (9 runs, local `qwen3:4b`):

| Metric | Result |
|---|---|
| Noise removed before the model sees anything | **74-79%** of events (about 35 of 149 kept) |
| Prompt size reduction (tokens) | **40-51%** versus sending the whole history |
| Retrieval of must-have evidence | Targeted at 100% of labelled key events, with hard negatives excluded (validated in the Step 3 and 5 evals) |
| Expected findings judged covered by the report | **41 of 93 (44%)** fully, plus 1 partial. A small 4B model leaves many findings out |
| Citations | Every citation checked against real event IDs and verbatim quotes |

Be honest with clients about the last two rows: the **retrieval and guard layers are strong; completeness of the written findings depends on the model**. A larger model raises coverage without changing the architecture (see section 7).

## 7. Taking it further in the real world

**Connect real data (the demo uses files)**
- Gmail / Microsoft 365 (OAuth + push), Slack Events API, Jira / Zendesk / ServiceNow webhooks, meeting-note tools (Otter, Fireflies, Teams transcripts). The 4-extractor design means each new source is one more parser that outputs the same event format.
- CRM link (Salesforce, HubSpot): pull the account, owner, contract value and renewal date into the dashboard.

**Improve quality**
- Swap in a stronger model: the model is a single environment variable, and Claude or another hosted model is a drop-in if data policy allows.
- Add human review: a CSM marks findings as confirmed or rejected, which builds a labelled set to tune prompts.
- Per-customer vocabulary and glossary caches for better tag extraction.

**Productize**
- Authentication, role-based access, per-client data isolation, audit log of who viewed which evidence.
- Notifications: alert when a commitment goes overdue, or when a customer message has had no reply for 48 hours. The silence-gap detector is already in place.
- Analytics: escalation causes by category, average time-to-resolution, promise-kept rate per team.
- Early warning: run the silence and commitment checks nightly across all projects, so you find problems *before* the client escalates.

**Scale**
- Move from one local GPU to a hosted queue with workers (the demo serialises one model job at a time).
- Index by tenant and project in PostgreSQL. The prefilter keeps the model's input to about 35 events regardless of how large the history grows.

## 8. Other cases it fits

The same pipeline applies wherever "what happened, who said what, what was promised" is hard to piece together:

| Domain | Use |
|---|---|
| **SLA and contract disputes** | Prove which commitments were made, to whom, and when. |
| **Customer churn post-mortems** | Reconstruct the months before a client left. |
| **Account handover** | Brief a new account manager on a project's full history in minutes. |
| **Delivery and PMO audits** | Check whether status reports matched internal reality ("all green" vs. the internal estimate). |
| **Incident post-mortems** | Build a causal timeline from chat and tickets, separating cause from side issue. |
| **Legal and compliance review** | Evidence-traceable chronology of communications. |
| **Professional services / agencies** | Defend billing and scope-change decisions with a documented trail. |
| **Employee offboarding risk** | Detect knowledge held only in one person's personal space. |

## 9. Limits you should state up front

- Findings are **decision support, not a verdict**. A human reads the evidence before replying.
- The demo dataset is synthetic. Accuracy on real, messier data must be measured per client.
- It only knows what was ingested. Phone calls and hallway promises are invisible, so reports say "no evidence shows ..." instead of guessing.
- Completeness of findings depends on model size (section 6).
- Real-channel connectors, authentication and multi-tenant isolation are future work, not in the current build.

## 10. One-line summary for your pitch

> *The Investigator rebuilds the full story of a customer escalation from your emails, chats and tickets, shows the original message behind every claim, and flags what your team promised, what slipped, and what the client was never told, so your response is fast and correct.*
