# The Investigator

**When a client escalates, find out what happened, in seconds instead of days, with every claim linked to the original message and a person deciding what goes back to the client.**

**[Live demo](https://investigator-iu72.onrender.com)** (no login; the free host sleeps when idle, so the first load can take about a minute)

![Overview of one escalated project: the client's complaint, the AI's short explanation, and the promises that are overdue, read from records](docs/img/overview.png)

> **The brief.** A client escalates a problem, and the team has to piece together what happened: who did what, when, what was promised, and what went wrong.
> The history is spread across tickets, emails and chat, so the answer takes days and the client waits.
> Build a tool to consolidate and organize context around a project, and give a clear picture of what has happened every step along the way.

## The result in one minute

| | |
|---|---|
| **What it is** | A desk for the person who owns an escalation. It reads the emails, chat, tickets and meeting notes of one project and answers: what happened step by step, who promised what, where it went wrong. Then it helps reply to the client. |
| **What makes it safe to use** | Promises and dates come from records, the AI only tells the story. Every reference opens the original message. Code checks the sources, quotes and dates. A person approves before anything is handed off, and nothing is ever sent automatically. |
| **What was tested** | 3 made-up projects, 448 messages in 4 channels (75% noise), 9 complaints, and a hidden answer key the app never reads. |
| **How well it works** | 98% of report sentences are backed by the messages, in about 8 seconds per report. **The weak points:** a third of the expected facts are stated only in part, and a draft can blame a side issue that was already solved. That is why a person reviews every report. |
| **How I would take it further** | Pilot on real escalations with a read-only copy of the data, add sign-in and an audit trail, then connect the live systems. |

## Why it is built this way

What a team tells a client is a commitment. A confident but wrong sentence ("our code caused the outage", "he deleted the files") is worse than a slow answer. So the tool is built around three questions a manager would ask: *Where does each claim come from? Who approved it? What did the AI leave out?*

| The brief asks | Today, by hand | In the tool |
|---|---|---|
| What happened, step by step | Search four systems one by one | One timeline from all four channels, and the chain of causes in the report |
| Who did what, when | Read everything; 3 of 4 messages do not matter | Noise is labelled once, the rest is filterable by person, source and date |
| What was promised | Remember it, or read again | A promise ledger: who, to whom, due date, status, proof, and who checked it |
| What went wrong | Write from memory, with a risk of blaming the wrong thing | Causes and communication gaps with sources, and "no evidence shows" where the records are silent |
| The client waits | Start from a blank page | A reply draft from the approved report. A person edits and sends it |

## How it works

```mermaid
flowchart LR
  R["Emails, chat,<br/>tickets, notes"] --> L["AI labels messages,<br/>links causes,<br/>lists promises"] --> P(["Person checks<br/>the promises"])
  P --> F["Complaint arrives:<br/>search finds about<br/>36 of 149 messages"] --> W["AI writes<br/>the report"] --> G["Code checks<br/>sources, quotes,<br/>dates"] --> H(["Person approves<br/>or corrects"]) --> D["AI drafts a reply,<br/>a person sends it"]
  classDef ai fill:#fff3d6,stroke:#b7791f,color:#1f2937
  classDef code fill:#e3f4ea,stroke:#2f855a,color:#1f2937
  classDef person fill:#e6edff,stroke:#2754c5,color:#1f2937
  class L,W,D ai
  class F,G code
  class P,H person
```

*Amber: AI. Green: code. Blue: a person.*

Every reference opens the original message:

![A report opened on its source: the original "all green" email from 1 December in the side panel](docs/img/report-source.png)

After approval the AI drafts the explanation for the client. The plan and its dates come from records, so the AI cannot invent one. Nothing is sent:

![An approved case handed to an owner, with the AI's draft reply to the client under it](docs/img/handoff-draft.png)

The full pipeline, the test data and its traps, the rules and the scope choices: **[docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)**.

## Try it in five minutes

The data is made up and **shared by everyone who opens the link**, so what you change is visible to others.

| # | Do this | Look for |
|---|---|---|
| 1 | **Dashboard**, then *Payment Reconciliation Dashboard* (Finora) | Three escalated projects and the stage of each case |
| 2 | **Overview** | The client's words, the AI's short explanation, and overdue promises read from records |
| 3 | **Report**, then press a blue reference such as **E29** | The original message in a side panel |
| 4 | **Evidence** | *Read by the AI but not cited*: what the AI saw and left out |
| 5 | **Findings & commitments** | Each promise, its proof, and who checked it |
| 6 | **Investigate & hand off** | Approve (a name and four confirmations), choose an owner, then **Draft client reply**. The stage you see depends on the last visitor |
| 7 | **Ask Investigator**, in PayNova: *"Was it our code that caused the 503 errors?"* | A direct answer with word-for-word quotes |
| 8 | **Ask Investigator**, in Finora: *"What is the contract value of this project?"* | It refuses to invent an answer |

![Ask Investigator answering whether the team's code caused the errors, with verbatim quotes as sources](docs/img/ask.png)

The AI runs on free quotas. If it says it could not give a usable answer, wait a minute and try again. All times are Vietnam time (GMT+7).

## Results

Measured from zero on 15 December 2026. The report step was improved and measured again on 17 December.

![Scorecard: promises, sources and search score above 90%; message type 80 to 85%; expected facts fully stated 44%, and 60% after the 17 December fix](docs/img/scorecard.svg)

**What is good.** No important message was dropped as noise. All 13 promises in the answer key were found with the right person and due day. The search found 97 to 98 of 102 required messages.

**What is not.**

- **Facts stated in part.** After the fix 60% of expected facts are fully stated, 35% partly and 5% are missing (it was 33% missing on the same data). That is from 8 reports, on complaints seen while fixing it, so expect less on new ones.
- **Wrong side issues.** 3 of 36 reports on 15 December drew a conclusion the evidence does not allow, and none of the 8 scored on 17 December. But 2 of the 5 drafts the main model wrote for the live demo that same day did: they listed a solved side issue as a cause. Reading the draft against the messages caught both, and they were replaced.
- **Promises outside the answer key are not scored.** The app holds 23, the key 13. One of the other ten, a weekly status update, was marked as kept on the strength of a single email. The check by a person corrected it.
- **The test is small.** The data is synthetic, and the judges are AI models from the same family as the writer.

Method, all numbers and known defects: **[docs/EVALUATION.md](docs/EVALUATION.md)**.

## From demo to production

| Phase | Goal | Done when |
|---|---|---|
| **0. This demo** | Prove the reasoning on made-up data | Done: measured and documented |
| **1. Pilot** | Real escalations on read-only exports, with sign-in, roles and redaction | Reviewers approve most reports without a major edit, and no unsupported claim reaches a client |
| **2. Inside the workflow** | Open a case from the client's ticket, save the reply as a helpdesk draft | The time from complaint to approved report is tracked and falling |
| **3. Prevent the escalation** | Warn on overdue promises and clients left waiting | Fewer formal escalations per project |

Time saved is **not measured yet**: *hours saved per month = escalations per month × (hours to answer today − minutes to review)*. The app stores when each report was created and approved, so a pilot can measure it from the first day.

Business fit, risks with real data and the measures of success: **[docs/PRODUCTION.md](docs/PRODUCTION.md)**.

## Stack and running it

One Python web server (standard library) and one HTML page on Render. PostgreSQL with pgvector on Neon. Gemini reads and writes, with Groq models as backup, and Cloudflare makes the search embeddings.

```
pip install -r requirements.txt
cp .env.example .env            # database and API keys
createdb investigator
python dump_db.py restore       # schema, messages, promises, vectors and reports
python app.py                   # http://127.0.0.1:8000
```

Needs Python 3.11 and PostgreSQL 15+ with pgvector. Configuration, rebuilding the data, deploying, tests and a file map: **[docs/SETUP.md](docs/SETUP.md)**.
