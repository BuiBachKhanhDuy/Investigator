# How The Investigator works

The data, the pipeline and the rules behind the app. The short version is in the [README](../README.md).

## 1. Part A: simulated data and how it is processed

```mermaid
flowchart TB
  subgraph c1["Code: make the raw deliveries clean"]
    direction LR
    R["483 raw<br/>deliveries"] --> R1["Drop 21<br/>replays"] --> R2["Merge 14<br/>split chats"] --> R3["Match sender<br/>to a person<br/>76 handles, 21 people"] --> R4["Remove<br/>quoted replies"]
  end
  subgraph c2["AI: read and label (Gemini)"]
    direction LR
    P1["Pass 1: label each message<br/>type, noise, tags, summary,<br/>due date, 25 per call"] --> P2["Pass 2: link each effect<br/>to its cause, across channels"] --> P3["List the promises<br/>who, to whom, what,<br/>when, status, proof"]
  end
  subgraph c3["Code and person: keep only what holds"]
    direction LR
    G1["Guard: links point back in time,<br/>proof comes after the promise,<br/>unknown names stay unknown"] --> D[("Database and<br/>search index<br/>448 messages<br/>23 promises")] --> H(["Person checks<br/>each promise"])
  end
  c1 --> c2 --> c3
  classDef ai fill:#fff3d6,stroke:#b7791f,color:#1f2937
  classDef code fill:#e3f4ea,stroke:#2f855a,color:#1f2937
  classDef person fill:#e6edff,stroke:#2754c5,color:#1f2937
  classDef data fill:#eef1f6,stroke:#64748b,color:#1f2937
  class R,D data
  class R1,R2,R3,R4,G1 code
  class P1,P2,P3 ai
  class H person
```

*Amber: AI. Green: plain code. Blue: a person. Grey: stored data.*

### 1.1 Why synthetic data, and what "realistic" means

Real client threads are confidential and come with no answer key, so I cannot say whether a tool got them right. The test data is therefore made up, but built to be **hard in the same ways real data is hard**. A checker script (`tools/validate_dataset.py` in the test-data folder) confirms it is internally consistent: every sender resolves to a person, causes come before effects, and the promises agree with the key.

| Real-world difficulty | How the data reproduces it | Size |
|---|---|---|
| Most messages do not matter | 75% are routine chatter. 63 of them are **hard negatives**: they use the incident's words (refund, sandbox, 503, handover, deadline) but are unrelated | 336 of 448 |
| Four systems, four formats | Email with signatures, greetings and quoted replies. Slack-style chat with threads. Jira-style tickets with keys and status changes. Meeting notes with several bullets in one note. Each source has its own id format | 46 email, 42 chat, 16 ticket, 8 meeting note among the 112 that matter |
| Delivery is messy | The same message arrives twice, and one chat message is split in two | 483 deliveries become 448 messages |
| One person, many names | A second chat handle, a work alias, a personal email used after leaving the company | 76 handles for 21 people |
| People work office hours | Business hours only, no weekends. The leaver is silent after the last day except from a personal address | all 448 messages |
| Causes are not one hop away | Chains of 3 to 8 linked messages across channels | per case |
| Promises are in every state | Delayed, broken, pending and overdue, and "pending but not due yet" controls | 13 promises in the answer key |
| The vendor is not in the room | In the outage case the provider is never an actor. Its words appear only as relayed by staff | INV-002 |

### 1.2 Three cases, each with a trap

Each case is an escalation that is *easy to get wrong*. The answer key lists the wrong conclusions a careless tool would draw.

| Case | What the evidence supports | Wrong conclusions to avoid |
|---|---|---|
| **INV-001 Finora**, payment reconciliation dashboard | The client confirmed refunds are excluded (5 Nov), then reversed it (25 Nov). An internal estimate (UAT not before 11 Dec) existed on 27 Nov but was never shared. The client was told "all green" on 1 Dec. The promised revised timeline never arrived | That the team misread the rule. That the rounding rule is the root cause. That the bank-file question contributed |
| **INV-002 PayNova**, payment gateway | The provider's sandbox failed from 19 Nov (errors and timeouts). Our signing code was ruled out with the provider's own sample. Production impact is not established | That our code caused it. That production was, or was not, affected. That the outage explains the late communication |
| **INV-003 Northstar**, CRM migration | A handover gap: the mapping draft in the leaver's personal space, the decision log on a returned laptop, the vault entry in his name | That he deleted the material on purpose. That the empty Region field is the client's data quality. That an earlier rate-limit issue contributed |

Each project has 3 complaint wordings (a formal escalation and two in the client's own vocabulary), 9 in total, so the search cannot rely on exact words.

### 1.3 Three files, one rule: the app never sees the key

| File | What it is | Does the app read it? |
|---|---|---|
| `raw_inputs.jsonl` | What the company's systems would deliver: 483 unlabelled messages | **Yes.** The only input of ingestion |
| `seed/events.jsonl`, `commitments.json` | The expected output of ingestion | **No.** Only the company directory (projects, people, handles) is loaded from `seed/` |
| `evaluation/ground_truth.json` | The answer key: true causes, expected facts, forbidden conclusions, key messages | **No.** Only the evaluation scripts |

This is called *blind ingestion*: the AI labels the raw messages without any hint, and the labels are scored afterwards.

### 1.4 Processing, step by step

| # | Step | Done by | What happens | Safeguard |
|---|---|---|---|---|
| 1 | Drop replays | Code | The same webhook delivered twice: the latest attempt wins | 483 to 462 |
| 2 | Merge split chats | Code | Same speaker, same channel, within 15 minutes: one message | 462 to 448 |
| 3 | Identify the sender | Code | A handle is resolved to a person through the identity table | 448 of 448 matched. An unknown sender stays empty, never guessed |
| 4 | Remove quoted replies | Code | Quoted older text is stripped, so an old sentence is not read as new | |
| 5 | Label | AI, pass 1 | Per channel, in batches of 25, with earlier messages as context: type (promise, blocker, scope change, decision, status, complaint, chatter), noise flag, tags, one-line summary, due date, likely cause | 0 important messages dropped as noise in 4 runs |
| 6 | Link cause to effect | AI, pass 2 | One call per project links messages across channels, for example an email request and the ticket that answers it | Code keeps only links that point back in time. "Likely cause" is shown only when both passes agree |
| 7 | List the promises | AI, then code | One call per project: who promised whom what, by when, status, and the message that proves the outcome | Proof must come after the promise. An unproven status falls back to pending. Unknown names stay unknown. The app holds 23 promises: the 13 in the answer key and 10 smaller ones the key does not list |
| 8 | Index for search | AI embeddings | Each message becomes a vector (`bge-m3`, with Gemini as standby) | The two vector spaces are never mixed |
| 9 | Check the promises | **Person** | On the Findings page, confirm or correct who, status and date | A report cannot be approved until its promises are checked |

Results of Part A are in [EVALUATION.md](EVALUATION.md).

## 2. Part B: from complaint to client

```mermaid
flowchart TB
  subgraph f["1. Find the evidence (code and search index)"]
    direction LR
    Q["Complaint and<br/>an 'as of' date"] --> Q1["Embed the complaint,<br/>pick its topic tags"] --> Q2["One SQL query:<br/>similar, tagged, cause chain,<br/>replies, silences, promises"] --> Q3["about 36 of<br/>149 messages"]
  end
  subgraph w["2. Write and verify"]
    direction LR
    W1["AI writes the report<br/>one call, closed world"] --> W2["Guard: drop unknown sources,<br/>replace inexact quotes,<br/>take dates from records"] --> W3["Promise ledger<br/>read from the database"]
  end
  subgraph h["3. People decide, then the client hears"]
    direction LR
    H1(["Check<br/>promises"]) --> H2(["Approve<br/>or correct"]) --> H3(["Pick<br/>an owner"]) --> H4["AI drafts the explanation,<br/>code adds plan and dates"] --> H5(["Edit and send<br/>it yourself"])
  end
  f --> w --> h
  classDef ai fill:#fff3d6,stroke:#b7791f,color:#1f2937
  classDef code fill:#e3f4ea,stroke:#2f855a,color:#1f2937
  classDef person fill:#e6edff,stroke:#2754c5,color:#1f2937
  classDef data fill:#eef1f6,stroke:#64748b,color:#1f2937
  class Q,Q3 data
  class Q1,Q2,W2,W3 code
  class W1,H4 ai
  class H1,H2,H3,H5 person
```

### 2.1 Finding the evidence

The complaint is turned into a vector and into topic tags. One SQL query, [`investigate_cte.sql`](../investigate_cte.sql), then collects, **only from messages up to the chosen "as of" date** (later messages do not exist yet):

- the 15 messages most similar in meaning, and up to 10 more chosen by tag or by type (blocker, scope change, complaint);
- the cause chain behind each, up to 10 steps back, and their direct effects and replies;
- **silences**: a client who waited more than 48 hours, or a project quiet for more than 72;
- every promise on the project.

Result: about 36 of 149 messages go to the AI, which shortens the prompt by about 42%.

### 2.2 Writing and verifying

One AI call first lists what was ruled out and where each fix stands now, then writes the root cause, the cause timeline, communication gaps, open issues and suggested actions. It must answer every question the complaint asks, including "the evidence does not show this". If Gemini fails, the call moves to a Groq model.
Code then checks the result before it is saved. If anything cannot be mapped to a real message, **nothing is saved**.

![A report opened on its source: the claim "all green" in the report, and the original email from 1 December in the side panel](img/report-source.png)

*Every reference such as E29 opens the original message, with the AI's "possible cause" link marked as a suggestion to check.*

### 2.3 Human gates

1. **Check the promises** on the Findings page: confirm or correct who, status and date. Changing a promise afterwards marks the report stale.
2. **Approve or correct.** The reviewer types their name, confirms four statements, or corrects the conclusion, the lists (communication gaps, what was ruled out, where it stands now) and the status of each issue. A list shows the messages the AI *read but did not cite*, so omissions are visible.
3. **Pick an owner.** Nothing is preselected. The app suggests actions, not people.
4. **Draft the reply.** Available only after approval, and only while the promises are unchanged.

### 2.4 The reply to the client

![An approved case handed to an owner, with the AI's draft reply to the client under it](img/handoff-draft.png)

*Real output for the Finora case, generated once and not edited. A reviewer would still fill in the last bracket, soften "a team member reported all green", and decide how much of the internal estimate to admit.*

The draft is a starting point for a person. Code, not the model, enforces these rules:

- The AI sees only the **approved** report, never the raw messages.
- Names of our own staff are removed before the AI sees the text (unless the client used the name). Internal source numbers are removed too.
- Sentences about fault, intent or responsibility are removed. If the client asks who is accountable, a bracket is added for a person to fill in.
- "No evidence shows X" becomes "we have no record of X", which is true of the records and never claims that X did not happen.
- Any date that is not in the report becomes `[check this date]`.
- **"What happens next" is built from records**: only promises made *to the client* and still pending. An overdue one gets `[new date to be confirmed]`, so the AI cannot invent a date.
- The draft is shown for editing. It is **not saved and not sent**.

## 3. The rules inside

The rules that decide what the user sees. Each has a test.

| Rule | Why | Where |
|---|---|---|
| A promise is **overdue** when it is not kept or cancelled and its due date is before the "as of" date. No due date means never overdue | One definition for the report and every page | `is_overdue` in [investigator.py](../investigator.py) |
| "As of" is the **date of the newest message**, not today's date | Demo data is frozen; the machine clock would make more promises overdue every day | `data_until` in [investigator.py](../investigator.py) |
| Every date and time is **Vietnam time (GMT+7)**, whatever the database or the visitor's computer uses | "Due 4 December" must end at the same moment on every page and in the report | `LOCAL` in [db.py](../db.py) |
| **Completed** needs a message that proves it; otherwise the status is *Unverified* | A deadline passing, or a model's say-so, is not proof | `brief_status` in [app.py](../app.py) |
| The client's own promises are labelled and not counted as our delivery | "Sarah will check with the auditors" is not our missed deadline | `build_ledger` in [investigator.py](../investigator.py) |
| The ledger and the "delivered" list are **built from records** | An early test model listed broken promises as delivered | `investigate` in [investigator.py](../investigator.py) |
| Unknown references are removed, inexact quotes replaced by the real sentence, event dates taken from the database | The model cannot invent a source or a date | `guard_report` in [investigator.py](../investigator.py) |
| An issue owner must be **named in the cited text**; an issue can never be marked Resolved by the AI | Sending a message does not make someone the owner | `guard_report` in [investigator.py](../investigator.py) |
| A complaint that speaks in the past tense of dates **after** the "as of" date is withheld from the model | A small model repeats such a complaint as fact | `written_later` in [investigator.py](../investigator.py) |
| "Messages the AI cites" counts messages the **AI's own text** cites, once each | Code adds the promise ledger's references; they say nothing about what the AI used | `ai_cited` in [app.py](../app.py) |
| Approval needs every promise checked, a name, four confirmations, and promises unchanged since the report | The check must be of this report, not an older one | `promise_gate`, `update_workflow` in [app.py](../app.py) |
| The reply draft needs an approved, non-stale report, and its plan comes from promises made to the client | The AI must not write a date | `client_draft` in [app.py](../app.py), `draft_reply` in [investigator.py](../investigator.py) |
| One AI job runs at a time | Free quotas, and one reviewer at a time | `BUSY` in [app.py](../app.py) |
| A model that fails is retried once, a rate limit is waited out or the next model used | Resilience without long hangs | [llm.py](../llm.py) |

## 4. Principles and scope choices

| Principle | In practice |
|---|---|
| **Records for facts, AI for the story** | Dates, promises, who promised, overdue or not: the report reads them from stored records and its writer cannot change them. The promise records start as an AI reading of the messages, so code checks them and a person confirms each one |
| **Closed world** | The AI sees only the messages found for this complaint, as of a chosen date. Where they are silent it must write "no evidence shows", never "X did not do Y" |
| **Every claim has a source** | Each sentence points to a message. A click opens the original. Code removes references that do not exist and replaces quotes that are not word for word |
| **A person decides** | Promises are checked, the report is approved, an owner is chosen, the reply is edited. Nothing leaves the tool on its own |
| **Measure against a hidden answer key** | The test data has a key with the true causes and the wrong conclusions to avoid. The app never reads it |

**The brief's questions and where they are answered**

| The brief asks | Where |
|---|---|
| What happened, step by step | Report 1 and the cause timeline; the full Timeline page, filterable |
| Who did what, when | Report 2; Timeline filtered by person, source and date |
| What was promised | Findings and commitments; Report 3 |
| What was delivered | Report 4: kept promises only, read from records |
| What went wrong | Report 5: causes, communication gaps, and what was ruled out |
| What is still open | Report 6: where each fix stands now, and the open issues |
| What next | Suggested actions; Report 7 |

**Scope choices.** Each was deliberate, and each is the first thing to change in a pilot.

| Left out | Why |
|---|---|
| Live connections to mail, chat and Jira | The demo has to prove the reasoning, not the plumbing. Messages are loaded from exported files |
| Login | The submission needs a link that opens at once. The data is made up. Reviewer names are self-declared, and [PRODUCTION.md](PRODUCTION.md) says what replaces that |
| Automatic sending | A wrong sentence to a client costs more than the minutes saved |
| Suggesting *who* should handle a case | The messages cannot show who the right person is. The app suggests *actions*, and a person picks the owner |
| Local AI models | One deploy path, one retry policy. Cloud models with a fallback chain |

I also tried several search variants (full-text fusion, graph walks, a reranker). None gave a clear gain on the 9 test complaints, so I kept the simpler pipeline.
