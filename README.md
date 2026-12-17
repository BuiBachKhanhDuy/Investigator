# The Investigator

**When a client escalates, find out what happened, in seconds instead of days, with every claim linked to the original message and a person deciding what goes back to the client.**

**[Live demo](https://investigator-iu72.onrender.com)** (no login; the free host sleeps when idle, so the first load can take about a minute)
 · [How it was measured](docs/EVALUATION.md)
 · [Setup and deploy](docs/SETUP.md)
 · [The test data](investigator_test_data_v2/investigator_test_data_v2/README.md)

![Overview of one escalated project: the client's complaint, the AI's short explanation, and the promises that are overdue, read from records](docs/img/overview.png)

> **The brief.** A client escalates a problem, and the team has to piece together what happened: who did what, when, what was promised, and what went wrong.
> The history is spread across tickets, emails and chat, so the answer takes days and the client waits.
> Build a tool to consolidate and organize context around a project, and give a clear picture of what has happened every step along the way.

## The result in one minute

| | |
|---|---|
| **What it is** | A desk for the person who owns an escalation. It reads the emails, chat, tickets and meeting notes of one project and answers: what happened step by step, who promised what, where it went wrong. Then it helps reply to the client. |
| **What makes it safe to use** | Facts come from records, the AI only tells the story. Every claim opens the original message. Code checks the sources, quotes and dates. A person approves before anything is handed off, and nothing is ever sent automatically. |
| **What was tested** | 3 made-up projects, 448 messages in 4 channels (75% noise), 9 complaints, and a hidden answer key. Measured from zero on 15 December 2026; the report step again on 17 December, after a fix. |
| **How well it works** | 98% of report sentences are backed by the messages, all 13 promises in the answer key found with the right person and due day, about 8 seconds per report. **The weak point** is what a report leaves out: before the fix 32% of the facts an expert would state were missing, after it 5%, with another 35% stated only in part. That second figure is from 8 reports, so a person always reviews. |
| **How I would take it further** | Pilot on real escalations with a read-only copy of the data, add sign-in and an audit trail, then connect the live systems. See [From demo to production](#9-from-demo-to-production). |

## Contents

1. [The problem](#1-the-problem)
2. [Approach](#2-approach)
3. [Part A: simulated data and how it is processed](#3-part-a-simulated-data-and-how-it-is-processed)
4. [Part B: from complaint to client](#4-part-b-from-complaint-to-client)
5. [Try the live app](#5-try-the-live-app)
6. [How it was measured, and the results](#6-how-it-was-measured-and-the-results)
7. [The rules inside](#7-the-rules-inside)
8. [Fit for the business problem](#8-fit-for-the-business-problem)
9. [From demo to production](#9-from-demo-to-production)
10. [Architecture, stack and running it](#10-architecture-stack-and-running-it)

---

## 1. The problem

A client writes a formal escalation. The delivery lead has until the end of the day to explain what happened and give a plan. To do that they must rebuild the story from four systems that do not talk to each other.

| Step | Today, by hand | With The Investigator |
|---|---|---|
| Collect | Search mail, chat, tickets and meeting notes one by one | One timeline per project, from all four channels |
| Separate signal from noise | Read everything; in the sample data 3 of 4 messages do not matter | Noise is labelled once at load time. The complaint gets about 36 of 149 messages |
| Find the promises | Remember them, or re-read | A promise ledger: who, to whom, what, due date, status, proof. A person confirms it |
| Explain what went wrong | Write from memory, with a risk of blaming the wrong thing | A cited report that says "no evidence shows" where the records are silent |
| Answer the client | Write from a blank page | A draft built from the approved report. A person edits and sends it |

**Why this is an operations problem, not only an AI problem.** What the team says to a client is a commitment. A confident but wrong sentence ("our code caused the outage", "he deleted the files") is worse than a slow answer. So the tool is built around three questions a manager would ask: *Where does each claim come from? Who approved it? What did the AI leave out?*

**Who uses it.** The delivery director or customer success lead who owns the escalation, with the project manager and tech lead as the people who fix it.

## 2. Approach

I started from the question a reviewer asks about every AI answer: *can I trust it enough to act on it?* Five principles follow from that.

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
| Login | The submission needs a link that opens at once. The data is made up. Reviewer names are self-declared, and the production section says what replaces that |
| Automatic sending | A wrong sentence to a client costs more than the minutes saved |
| Suggesting *who* should handle a case | The messages cannot show who the right person is. The app suggests *actions*, and a person picks the owner |
| Local AI models | One deploy path, one retry policy. Cloud models with a fallback chain |

I also tried several search variants (full-text fusion, graph walks, a reranker). None gave a clear gain on the 9 test complaints, so I kept the simpler pipeline.

## 3. Part A: simulated data and how it is processed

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

### 3.1 Why synthetic data, and what "realistic" means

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

### 3.2 Three cases, each with a trap

Each case is an escalation that is *easy to get wrong*. The answer key lists the wrong conclusions a careless tool would draw.

| Case | What the evidence supports | Wrong conclusions to avoid |
|---|---|---|
| **INV-001 Finora**, payment reconciliation dashboard | The client confirmed refunds are excluded (5 Nov), then reversed it (25 Nov). An internal estimate (UAT not before 11 Dec) existed on 27 Nov but was never shared. The client was told "all green" on 1 Dec. The promised revised timeline never arrived | That the team misread the rule. That the rounding rule is the root cause. That the bank-file question contributed |
| **INV-002 PayNova**, payment gateway | The provider's sandbox failed from 19 Nov (errors and timeouts). Our signing code was ruled out with the provider's own sample. Production impact is not established | That our code caused it. That production was, or was not, affected. That the outage explains the late communication |
| **INV-003 Northstar**, CRM migration | A handover gap: the mapping draft in the leaver's personal space, the decision log on a returned laptop, the vault entry in his name | That he deleted the material on purpose. That the empty Region field is the client's data quality. That an earlier rate-limit issue contributed |

Each project has 3 complaint wordings (a formal escalation and two in the client's own vocabulary), 9 in total, so the search cannot rely on exact words.

### 3.3 Three files, one rule: the app never sees the key

| File | What it is | Does the app read it? |
|---|---|---|
| `raw_inputs.jsonl` | What the company's systems would deliver: 483 unlabelled messages | **Yes.** The only input of ingestion |
| `seed/events.jsonl`, `commitments.json` | The expected output of ingestion | **No.** Only the company directory (projects, people, handles) is loaded from `seed/` |
| `evaluation/ground_truth.json` | The answer key: true causes, expected facts, forbidden conclusions, key messages | **No.** Only the evaluation scripts |

This is called *blind ingestion*: the AI labels the raw messages without any hint, and the labels are scored afterwards.

### 3.4 Processing, step by step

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

Results of Part A are in [section 6](#6-how-it-was-measured-and-the-results).

## 4. Part B: from complaint to client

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

### 4.1 Finding the evidence

The complaint is turned into a vector and into topic tags. One SQL query, [`investigate_cte.sql`](investigate_cte.sql), then collects, **only from messages up to the chosen "as of" date** (later messages do not exist yet):

- the 15 messages most similar in meaning, and up to 10 more chosen by tag or by type (blocker, scope change, complaint);
- the cause chain behind each, up to 10 steps back, and their direct effects and replies;
- **silences**: a client who waited more than 48 hours, or a project quiet for more than 72;
- every promise on the project.

Result: about 36 of 149 messages go to the AI, which shortens the prompt by about 42%.

### 4.2 Writing and verifying

One AI call first lists what was ruled out and where each fix stands now, then writes the root cause, the cause timeline, communication gaps, open issues and suggested actions. It must answer every question the complaint asks, including "the evidence does not show this". If Gemini fails, the call moves to a Groq model.
Code then checks the result before it is saved. If anything cannot be mapped to a real message, **nothing is saved**.

![A report opened on its source: the claim "all green" in the report, and the original email from 1 December in the side panel](docs/img/report-source.png)

*Every reference such as E29 opens the original message, with the AI's "possible cause" link marked as a suggestion to check. The screenshots are from 15 December; reports written since the 17 December fix also show what was ruled out and where things stand now.*

### 4.3 Human gates

1. **Check the promises** on the Findings page: confirm or correct who, status and date. Changing a promise afterwards marks the report stale.
2. **Approve or correct.** The reviewer types their name, confirms four statements, or corrects the conclusion, the lists (communication gaps, what was ruled out, where it stands now) and the status of each issue. A list shows the messages the AI *read but did not cite*, so omissions are visible.
3. **Pick an owner.** Nothing is preselected. The app suggests actions, not people.
4. **Draft the reply.** Available only after approval, and only while the promises are unchanged.

### 4.4 The reply to the client

![An approved case handed to an owner, with the AI's draft reply to the client under it](docs/img/handoff-draft.png)

*Real output for the Finora case, generated once and not edited. A reviewer would still delete the last bracket (11 December had not happened yet as of 10 December) and decide whether to keep the admission in paragraph 2.*

The draft is a starting point for a person. Code, not the model, enforces these rules:

- The AI sees only the **approved** report, never the raw messages.
- Names of our own staff are removed before the AI sees the text (unless the client used the name). Internal source numbers are removed too.
- Sentences about fault, intent or responsibility are removed. If the client asks who is accountable, a bracket is added for a person to fill in.
- "No evidence shows X" becomes "we have no record of X", which is true of the records and never claims that X did not happen.
- Any date that is not in the report becomes `[check this date]`.
- **"What happens next" is built from records**: only promises made *to the client* and still pending. An overdue one gets `[new date to be confirmed]`, so the AI cannot invent a date.
- The draft is shown for editing. It is **not saved and not sent**.

## 5. Try the live app

**[https://investigator-iu72.onrender.com](https://investigator-iu72.onrender.com)**: no login. The data is made up and **shared by everyone who opens the link**, so what you change is visible to others.

### A five-minute tour

| # | Do this | Look for |
|---|---|---|
| 1 | Open the **Dashboard** and choose *Payment Reconciliation Dashboard* (Finora) | Three escalated projects, each with its case stage, open promises and unresolved issues |
| 2 | **Overview** | The client's words, the AI's short explanation (tagged *AI-written*), and overdue promises (tagged *From records*). Press **View** to read the message behind a promise |
| 3 | **Timeline** | The messages that matter, oldest first. Filter by person, source or date |
| 4 | **Report**, then press a blue reference such as **E29** | The original email opens in a side panel. Each section says whether it is read from records or written by the AI |
| 5 | **Evidence** | *Read by the AI but not cited*: what the AI saw and left out. Check it before you trust the conclusion |
| 6 | **Findings & commitments** | The promise ledger, with who checked each promise and when. Correct one to see the report go stale |
| 7 | **Investigate & hand off** | Approve (type a name, tick four boxes), choose an owner, then **Draft client reply**. *The stage you see depends on the last visitor, because the data is shared: an approved case has **Reopen the check** under "Found a mistake?"* |
| 8 | **Ask Investigator** | A free-form question about one project, answered from its messages with quotes |

### Things worth trying

| Try | What it shows |
|---|---|
| In PayNova, ask *"Was it our code that caused the 503 errors?"* | A direct answer with word-for-word quotes: the team's own test with the provider's sample request ruled the code out |
| In Finora, ask *"What is the contract value of this project?"* | "The evidence does not show this": it refuses to invent |
| On **Investigate & hand off**, change *Example wording* and press **Investigate** | The same facts come back for a differently worded complaint (about 10 to 20 seconds) |
| Set **Investigate as of** to an early December date | The report knows only what had happened by then, and a complaint that speaks of later dates is withheld from the AI |
| Use the *Complaint* box with your own text | An escalation the answer key never saw |

![Ask Investigator answering whether the team's code caused the errors, with three verbatim quotes as sources](docs/img/ask.png)

**Good to know.** *Investigate*, *Ask* and *Draft client reply* call AI services on free quotas. If you see "The AI could not give a usable answer. Try again in a minute", wait a little. One AI job runs at a time. The first page load can take up to a minute while the free host wakes up. All times are Vietnam time (GMT+7).

## 6. How it was measured, and the results

### 6.1 Method

- **Hidden answer key.** The key lists the true causes, 5 expected facts per case, the conclusions that must not be drawn, the key messages, and the required messages for search.
- **From zero, three times.** New databases and no cached answers. The raw messages were read, linked and indexed three separate times, then 9 complaints were investigated on each, giving 27 reports. Nine more were written from the live demo's data, and nine by the backup writer: **45 reports in total**, of which 36 are from the main writer.
- **AI judges.** `gemini-3.5-flash` graded all 45 reports (is each expected fact stated, is each sentence backed by the messages, was a forbidden conclusion drawn). A second judge, `gemini-3.8-flash`, graded 21 of them as a check: the two agree on 95 of 105 facts and 364 of 376 sentences.
- **Measured again after the fix.** On 17 December the report step was changed (6.3) and scored by the first judge on the live demo's data: 8 of the 9 complaints, because the free AI quota ran out before the ninth.
- **Recounted.** A separate script recomputed the counts from the databases and the key.

![Scorecard: promises, sources and search score above 90%; message type 80 to 85%; expected facts fully stated 44%, and 60% after the 17 December fix](docs/img/scorecard.svg)

### 6.2 Results

All rows are from 15 December.

| Stage | What was checked | Result |
|---|---|---|
| **Reading the messages** | Important messages wrongly dropped as noise | **0** in all 4 runs |
| | Noise removed | 309 to 314 of 336 |
| | Message type correct, the 112 that matter | 80 to 85% |
| | Promises found, right person and due day | **13 of 13** |
| | Promise status correct | 11 to 12 of 13 |
| | Cause link to the exact message | 58 to 68% (the weakest part of reading) |
| **Finding the evidence** | Required messages found | 97 to 98 of 102 |
| | Misleading messages let in | 3 to 4 over 9 complaints |
| **The report** | Sentences fully backed by the messages | **601 of 627 (96%)** |
| | Expected facts: fully, partly, missing | 79 (44%), 43 (24%), 58 (**32%**) of 180 |
| | Reports with a forbidden conclusion | **3 of 36** |
| | Key messages cited | 174 of 276 (63%) |
| | Promise ledger correct | 144 of 156 |
| | Time per report | median 6.7 s, longest 18.7 s |
| | Size per report | about 5,300 tokens in, 1,900 out |

### 6.3 What the numbers say, and what was fixed

- **What the report says can be trusted.** Citations are valid by construction, and 96% of sentences are backed by the messages.
- **What it left out was the weak point.** Of 58 missing facts, 43 had the deciding message *in the prompt*, so the gap was in the writing, not the search. The writer followed the chain of causes and dropped what was ruled out and where things stand now.
- **The fix (17 December).** The writer now has to list those two things before it names a cause, and code puts the date of the source message on each entry. On the same data:

| | Before (9 reports) | After (8 reports) |
|---|---|---|
| Expected facts fully stated | 18 of 45 (40%) | **24 of 40 (60%)** |
| Partly stated | 12 (27%) | 14 (35%) |
| Missing | 15 (33%) | **2 (5%)** |
| Sentences fully backed by the messages | 151 of 157 (96%) | 194 of 197 (98%) |
| Forbidden conclusions | 1 of 27 | 0 of 24 |
| Key messages cited | 42 of 69 (61%) | 44 of 63 (70%) |
| Time per report, median | 6.0 s | 8.0 s |

- **The fix was written while looking at these same complaints**, so expect a smaller gain on new ones.
- **A person is still needed.** A third of the facts are stated only in part, often without a detail such as the exact hour. On 15 December 3 of 36 reports reached a conclusion the evidence does not allow.

### 6.4 Known defects

| Defect | Effect |
|---|---|
| A timeline step can show the wrong promise record when one message holds two promises | States something false in 3 of 12 Finora reports, and still in 1 of 2 after the fix. The ledger in the same report is right |
| The complaint's wording is repeated as fact ("month-end close failed", though it was done by hand) | An unsupported sentence |
| The conclusion does not always carry its source numbers | 2 of 8 reports after the fix. The lists and the timeline under it do |
| One provider notice is never found, because the cause link to it was never made | The search misses 1 of 102 required messages |
| One noise message is always labelled important | It reaches every Finora report. No report was seen to blame it |

### 6.5 What this does not show

- **Added after the measurement, and not scored by the judges:** the corrected source count, the suggested actions, corrections made by a person, and the client reply draft. The drafts were checked by tests and by reading about 15 of them during development.
- **The data is small, synthetic and was used during development**, so expect lower scores on real projects.
- **Both judges are Gemini models**, like the main writer, so they may share its blind spots. No person has checked the verdicts, and differences of 3 facts or fewer between sets of 9 reports are noise.
- Full method, causes and limits: [docs/EVALUATION.md](docs/EVALUATION.md).

## 7. The rules inside

The rules that decide what the user sees. Each has a test.

| Rule | Why | Where |
|---|---|---|
| A promise is **overdue** when it is not kept or cancelled and its due date is before the "as of" date. No due date means never overdue | One definition for the report and every page | `is_overdue` in [investigator.py](investigator.py) |
| "As of" is the **date of the newest message**, not today's date | Demo data is frozen; the machine clock would make more promises overdue every day | `data_until` in [investigator.py](investigator.py) |
| Every date and time is **Vietnam time (GMT+7)**, whatever the database or the visitor's computer uses | "Due 4 December" must end at the same moment on every page and in the report | `LOCAL` in [db.py](db.py) |
| **Completed** needs a message that proves it; otherwise the status is *Unverified* | A deadline passing, or a model's say-so, is not proof | `brief_status` in [app.py](app.py) |
| The client's own promises are labelled and not counted as our delivery | "Sarah will check with the auditors" is not our missed deadline | `build_ledger` in [investigator.py](investigator.py) |
| The ledger and the "delivered" list are **built from records** | An early test model listed broken promises as delivered | `investigate` in [investigator.py](investigator.py) |
| Unknown references are removed, inexact quotes replaced by the real sentence, event dates taken from the database | The model cannot invent a source or a date | `guard_report` in [investigator.py](investigator.py) |
| An issue owner must be **named in the cited text**; an issue can never be marked Resolved by the AI | Sending a message does not make someone the owner | `guard_report` in [investigator.py](investigator.py) |
| A complaint that speaks in the past tense of dates **after** the "as of" date is withheld from the model | A small model repeats such a complaint as fact | `written_later` in [investigator.py](investigator.py) |
| "Messages the AI cites" counts messages the **AI's own text** cites, once each | Code adds the promise ledger's references; they say nothing about what the AI used | `ai_cited` in [app.py](app.py) |
| Approval needs every promise checked, a name, four confirmations, and promises unchanged since the report | The check must be of this report, not an older one | `promise_gate`, `update_workflow` in [app.py](app.py) |
| The reply draft needs an approved, non-stale report, and its plan comes from promises made to the client | The AI must not write a date | `client_draft` in [app.py](app.py), `draft_reply` in [investigator.py](investigator.py) |
| One AI job runs at a time | Free quotas, and one reviewer at a time | `BUSY` in [app.py](app.py) |
| A model that fails is retried once, a rate limit is waited out or the next model used | Resilience without long hangs | [llm.py](llm.py) |

## 8. Fit for the business problem

| The pain in the brief | What the tool does | Where |
|---|---|---|
| "The answer takes days" | One search and one report per complaint: about 8 seconds to draft, plus the person's check | Investigate |
| "Who did what, when" | A timeline of the messages that matter, filterable by person, source and date, each opening the original | Timeline, Report 2 |
| "What was promised" | A ledger from records, with status, proof message, and who checked it | Findings |
| "What went wrong" | Causes and communication gaps, each cited, with the omissions listed | Report 5, Evidence |
| "The client waits" | A reply draft with the plan built from records | Hand off |

**Control and audit.** Every human step is stored with who and when: promise corrections (with the old values), edits to the conclusion, approval, owner, resolve, close, reopen. Reopening removes the approval, so a corrected report is checked again.

**What was measured, what is assumed.**

| Statement | Status |
|---|---|
| A report is drafted in seconds | **Measured**: median 6.7 s per report on 15 December and 8.0 s after the fix, on the sample, not counting the person's check |
| The AI reads a quarter of the messages | **Measured on the sample**: about 36 of 149. The sample is 75% noise by design; the real share is unknown |
| It saves days per escalation | **Not measured.** It depends on how long collecting takes today. *Hours saved per month = escalations per month × (hours to answer today − minutes to review)* |

The app stores when each report was created and approved, so the review time can be measured from the first day of a pilot.

**Where it does not fit yet.** Languages other than English (untested). Attachments, screenshots and call recordings (not read). Patterns across projects (one project at a time). Anything that needs legal-grade evidence: the report is a working aid, and the original messages remain the evidence.

## 9. From demo to production

| Phase | Goal | What gets built | Done when (proposed, to agree with the delivery lead) |
|---|---|---|---|
| **0. This demo** | Prove the reasoning | Made-up data, exported files, no login, free-tier AI | Done: measured, documented |
| **1. Pilot** | Real escalations, read-only | Read-only connectors or exports from mail, chat, tickets and notes, loaded each night. Single sign-on and roles. Real names in the audit log. Redaction of personal data before the AI call. A reviewed list of senders the app could not match. A golden set from 20 to 30 past escalations, run on every change to a prompt or model | Reviewers approve most reports without a major edit. No unsupported claim reaches a client during the pilot |
| **2. Inside the workflow** | Fewer clicks, faster loop | Open a case from the client's ticket or email. Save the approved reply as a helpdesk draft. Notify the owner. A KPI page. Reviewer edits become new test cases | Median time from complaint to approved report is tracked and falling |
| **3. Prevent the escalation** | Warn before the client writes | Use signals the tool already computes: overdue promises, a client waiting more than 48 hours, an internal estimate that contradicts what the client was told. A weekly digest per project | Fewer formal escalations per project |

**What changes with real data**

| Risk | What limits it today | Needed for production |
|---|---|---|
| A wrong claim reaches a client | Code-checked sources, human approval, drafts never sent | A second reviewer for high-impact cases, and a sample audit of approved reports |
| Reviewers approve without reading | Four confirmations and a promise check | Track time to approve and edit rate, and audit at random |
| Client data leaves the company | The demo uses made-up data only | Vendor terms with no training and no retention, regional hosting, redaction, or a self-hosted model |
| A model changes or goes down | Fallback chain and one retry policy | Pinned versions and the golden set as a gate |
| A person is blamed unfairly | The prompt forbids statements of fault; drafts remove names | A policy on who may see internal reports |
| Cost grows | About 5,800 tokens in and 2,300 out per report | A budget alert per team, a smaller model for Ask |
| Search gets slow | Exact scan of one project, fine at this size | A vector index and per-project partitions at tens of thousands of messages |

**How I would know it works.** Time from complaint to approved report; how often reviewers edit the conclusion or correct a promise; how many unsupported claims reviewers find; how many "read but not cited" messages reviewers promote into the conclusion; repeat escalations per project; time to reply to the client. Most of these are already stored.

## 10. Architecture, stack and running it

```mermaid
flowchart LR
  B["Browser<br/>one HTML page"] <--> A["Python web server<br/>on Render"]
  A <--> D[("PostgreSQL + pgvector<br/>on Neon")]
  A --> C["Cloudflare<br/>search embeddings"]
  A --> G["Gemini<br/>reads and writes"]
  G -. "if it fails" .-> Q["Groq<br/>backup writers"]
```

| Layer | Choice | Why |
|---|---|---|
| Web | Python standard library server, one HTML file, no build step | Nothing to install or break; the page is easy to read |
| Data | PostgreSQL with pgvector | Messages, promises, reports and search vectors in one transaction-safe place |
| Search | One SQL query with recursive cause links | Search, causes, silences and promises in a single readable query |
| Reading and writing | Gemini first, then Groq models | Cheap and fast, with a fallback when a free tier is busy |
| Embeddings | Cloudflare `bge-m3`, Gemini as standby | Two separate vector columns, never compared with each other |

**Run it locally** (needs Python 3.11 and PostgreSQL 15+ with pgvector):

```
pip install -r requirements.txt
cp .env.example .env            # database and API keys
createdb investigator
python dump_db.py restore       # schema, messages, promises, vectors and reports
python app.py                   # http://127.0.0.1:8000
```

The rest (configuration, rebuilding the data from raw messages, deploying, the data model, tests and a file map) is in **[docs/SETUP.md](docs/SETUP.md)**. The tests need no AI key, but run them on a local copy of the database, not the live one.
