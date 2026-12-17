# Setup, deploy and tests

Everything a developer needs to run, rebuild, deploy and test The Investigator. The overview is in the [README](../README.md).

## Requirements

- Python 3.11
- PostgreSQL 15 or newer with the `pgvector` extension
- API keys: Gemini (writes and reads), Groq (backup writer), Cloudflare Workers AI (search embeddings). All three have free tiers.

## Quick start: the ready-made data

The repository carries a dump of the database: the 448 messages, the 23 checked promises, the search vectors and three reports.
No AI call is needed to look around.

```
pip install -r requirements.txt
cp .env.example .env            # fill in the database and the API keys
createdb investigator
python dump_db.py restore       # schema + data from db_dump.json.gz (needs an empty database)
python app.py                   # http://127.0.0.1:8000
```

The AI keys are only used when you press Investigate, Ask or Draft client reply.
`python dump_db.py dump` writes the current database back to `db_dump.json.gz`.

## Configuration

Set these in `.env`, or as real environment variables on a host (those win over the file). Names are case-sensitive.

| Name | Used for | Default |
|---|---|---|
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | PostgreSQL connection | none |
| `Gemini_API_KEY` | first report writer, message reader, judge | none |
| `groq_API_KEY` | backup writers | none |
| `CLOUDFLARE_API_KEY`, `CLOUDFLARE_ACCOUNT_ID` | search embeddings (`bge-m3`) | none |
| `HOST`, `PORT` | `HOST=0.0.0.0` on a host; the host also gives `PORT` | `127.0.0.1`, `8000` |
| `INVESTIGATOR_MODEL` | writer chain, comma separated, tried in order | `gemini-3.5-flash-lite,openai/gpt-oss-120b,qwen/qwen3.8-27b` |
| `EXTRACTOR_MODEL` | model that reads the raw messages | `gemini-3.5-flash-lite` |
| `JUDGE_MODEL` | model that grades reports in the evaluation | `gemini-3.8-flash` |

Times are stored with their time zone and always shown in Vietnam time (GMT+7), set by `LOCAL` in `db.py`, whatever zone the database or the host uses.

The two embedding models (Cloudflare first, Gemini as standby) live in separate columns. Their vectors are never compared with each other.

## Rebuild the data from the raw messages

This is the full pipeline from the README, Part A. It spends API quota.

```
psql -v ON_ERROR_STOP=1 -1 -d investigator -f schema.sql   # empty database
python seed_v2.py              # projects, people, handles (and the answer-key events, replaced in the next step)
python ingest.py --reset       # read raw_inputs.jsonl blind: clean, label, link, list promises
python embed.py --all          # search vectors
```

- `ingest.py --reset` deletes the stored messages of the database in `.env` first. Never point it at a database you want to keep.
- Model answers are cached in `.extract_cache/` (not in git). Delete that folder to read everything again from zero.
- `python ingest.py --dry-run --limit 20` shows what would be written without writing anything.
- `python ingest.py --promises` reads only the promises again. Promises a person has checked are left alone.

## Run the evaluation

Use a separate, empty database: the evaluation briefly writes to the one in `.env`.

```
python eval_ingestion.py                          # how well the messages were read, no API calls
INVESTIGATOR_MODEL=gemini-3.5-flash-lite JUDGE_MODEL=gemini-3.5-flash python eval_investigation.py --runs my_run.json
python eval_investigation.py --rescore --runs my_run.json    # print the scores again, no API calls
```

In PowerShell set the variables first with `$env:NAME = "value"`. If a run stops on an error, add `--resume`.
Method, results and limits: [EVALUATION.md](EVALUATION.md). The free Gemini tier allows about 20 requests a day per judge model.

## Deploy (Render for the app, Neon for the database)

The live demo runs this way, on free tiers.

1. **Database.** Create a Neon project. `pgvector` is available there. Point `.env` at it and run `python dump_db.py restore` once.
2. **App.** Create a Render web service from the repository.
   Build command `pip install -r requirements.txt`, start command `python app.py`.
3. **Environment.** Add the values above on Render, plus `HOST=0.0.0.0`. Render supplies `PORT`.
4. **Updating.** Push to `main`, then press **Manual Deploy, Deploy latest commit**.
   *Restart* runs the build that is already there and does not pick up new code.

There is **no login**: anyone with the link can read the data, run the AI and change case records, and the reviewer name is self-declared.
Use it with made-up data only. See the production section of the README for what changes before real data is used.

## Tests

Each file runs on its own: `python test/test_app.py`. `pytest` is not needed.

| File | Covers | Calls an AI API |
|---|---|---|
| `test_app.py` | every web route, review flow, source counting, reply draft route | no |
| `test_pages.py` | opens each page in headless Chrome or Edge and checks what is on screen | no |
| `test_investigator.py` | report guard, references, dates, reply draft rules | no |
| `test_retrieval.py`, `test_ingest.py`, `test_llm.py`, `test_eval_investigation.py` | search, loading, retry policy, scoring | no |
| `test_schema.py` | `schema.sql` rebuilds the database exactly | no |
| `test_embeddings.py`, `test_promises_live.py` | real embedding and promise calls | **yes** |

Run the tests on a **local copy** of the database, not the live one: they write test rows (rolled back) and `test_schema.py` creates a temporary database.
`test_pages.py` is skipped with a message when no Chrome or Edge is installed.

## Data model

```mermaid
erDiagram
  projects ||--o{ events : "has"
  projects ||--o{ commitments : "has"
  projects ||--o{ escalations : "has"
  actors ||--o{ actor_identities : "has handles"
  actors ||--o{ events : "writes"
  events ||--o{ events : "parent = likely cause"
  events ||--o{ commitments : "message that made the promise"
  actors ||--o{ commitments : "promised by and to"

  events {
    uuid id
    string source_channel "EMAIL CHAT TICKET MEETING_NOTE"
    string event_type "PROMISE BLOCKER SCOPE_CHANGE DECISION STATUS_UPDATE COMPLAINT CHATTER"
    bool is_noise
    timestamptz occurred_at
    uuid parent_event_id
    text raw_content
    vector embedding "1024, bge-m3"
  }
  commitments {
    uuid id
    string status "PENDING KEPT DELAYED BROKEN CANCELLED"
    timestamptz due_date
    uuid resolution_event_id "message that proves the outcome"
    jsonb review "who checked it, what changed"
  }
  escalations {
    uuid id
    string status "OPEN INVESTIGATING RESOLVED CLOSED"
    text complaint_text
    jsonb investigation_report "report, citations, workflow history"
  }
```

- A report is one row in `escalations`. Its `investigation_report` holds the AI text, the promise ledger, the citations, and under `workflow` every human step with who and when (approve, edit, assign, resolve, close, reopen).
- There is no vector index on purpose: search is an exact scan of one project's messages, which is fast at this size. See the production section of the README for when that changes.

## Files

| File | Job |
|---|---|
| `app.py`, `web/index.html` | web server (standard library only) and the single-page UI |
| `investigator.py`, `investigate_cte.sql` | search query, report prompt, code guard, reply draft |
| `ingest.py`, `embed.py`, `llm.py` | reading the raw messages, embeddings, model chain with retries and fallbacks |
| `schema.sql`, `dump_db.py`, `db.py`, `seed_v2.py` | database structure, backup and restore, loading the company directory |
| `eval_ingestion.py`, `eval_investigation.py` | measure the AI steps against the answer key |
| `investigator_test_data_v2/` | the made-up company history, its answer key and a validity checker |
| `docs/EVALUATION.md`, `docs/eval_2026-12-15/`, `docs/eval_2026-12-17/` | measured results, causes and raw scores |
