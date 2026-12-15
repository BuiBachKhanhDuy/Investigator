# The Investigator

**Live demo:** https://investigator-iu72.onrender.com (login code sent with the submission; the free host sleeps when idle, so the first load can take about a minute).

A client escalates a complaint. The history is spread over emails, chat, tickets and meeting notes.
The Investigator reads all of it for one project and answers: **what happened, step by step, who promised what, and where did it go wrong**, with every claim linked to the original message.

A person then checks the promises the AI found, approves or corrects the report, and hands the case to an owner.

## What it does

1. **Ingest** – each message is classified (promise, blocker, scope change, decision, complaint, noise…) and promises are extracted into a ledger.
2. **Retrieve** – hybrid search (keywords + vector similarity) finds the messages that matter for the complaint.
3. **Write** – one model call writes the root cause, timeline, communication gaps and next steps.
4. **Guard** – code, not the model, drops citations that do not exist, replaces quotes that are not verbatim, takes dates from the records and builds the promise ledger from the database.
5. **Review** – a person checks each promise, then approves or corrects the report. Messages the AI read but did not cite are listed so nothing is hidden.

The data is a made-up set of three projects (448 messages) in `investigator_test_data_v2/`.

## How well it works

Measured on 15 December 2026 on the made-up data, from zero, over 36 reports:

| | Result |
|---|---|
| Report sentences fully backed by the messages | 96% |
| Promises found, with the right person and due day | 13 of 13 |
| Required messages found by the search | 97 to 98 of 102 |
| Facts an expert report should contain | 44% fully stated, 24% partly, 32% missing |
| Reports with a conclusion the evidence does not allow | 3 of 36 |
| Time per report | median 6.7 s |

What the report says is reliable, but it leaves things out, which is why a person reviews every report.
Method, causes, known defects and limits: [docs/EVALUATION.md](docs/EVALUATION.md).

## Run it

Needs Python 3.11 and PostgreSQL 15+ with the `pgvector` extension.

```
pip install -r requirements.txt
cp .env.example .env            # fill in the database and the API keys
createdb investigator
python dump_db.py restore       # schema + the ready-made data, reports and embeddings
python app.py                   # http://127.0.0.1:8000
```

`python dump_db.py dump` writes the current database back to `db_dump.json.gz`.

To rebuild the data from the raw messages instead (spends API quota):
`psql -d investigator -f schema.sql` (empty database), `python seed_v2.py`, `python ingest.py --reset`, `python embed.py --all`.
`--reset` deletes the stored messages of the database in `.env`.

## Put it online

Set these as environment variables on the host: the `DB_*` and API key values from `.env.example`, `ACCESS_CODE` (any secret), `HOST=0.0.0.0` and its `PORT`. Start command: `python app.py`.
The app refuses to listen beyond the local computer without an `ACCESS_CODE`. Everything except the login page needs the code.

## Tests

```
python test/test_app.py          # also: test_investigator, test_pages, test_schema, test_llm, test_ingest, ...
```

`test_embeddings.py` and `test_promises_live.py` call the real APIs and spend quota. The rest make no API calls but need the database in `.env`:
use a local copy, not the live one, because they write test rows (rolled back) and `test_schema.py` creates a temporary database.

## Files

| File | Job |
|---|---|
| `app.py`, `web/index.html` | web server and the single-page UI |
| `investigator.py`, `investigate_cte.sql` | retrieval, report prompt, code guard |
| `ingest.py`, `embed.py`, `llm.py` | message reading, embeddings, model chain with fallbacks |
| `schema.sql`, `dump_db.py`, `db.py` | database |
| `eval_ingestion.py`, `eval_investigation.py` | measure the AI steps against the answer key |
| `docs/EVALUATION.md`, `docs/eval_2026-12-15/` | measured results, causes and raw scores |
