# How The Investigator was measured

Measured on 15 December 2026, from zero: new databases, no cached model answers. The report step was then changed and measured again on 17 December: see [the update](#update-17-december-2026). Sections without a date describe 15 December.

## Summary

- **What the report says can be trusted.** 96% of its sentences are fully backed by the messages, and every saved citation points to a real message with a word-for-word quote.
- **What the report leaves out is the weak point.** Of the facts an expert report should contain, 44% are fully stated, 24% partly and 32% are missing.
- **The gap is mostly in the writing, not the search.** In 74% of the misses the deciding message had been given to the model, which did not use it.
- **A person still has to review.** 3 of 36 reports reached a conclusion the evidence does not allow.

## Update, 17 December 2026

**What changed.** The writer left out facts that are not causes (see "Why it misses what it misses"). It now fills two more parts before it names a cause: `ruled_out` (suspects cleared, and what was done as agreed) and `current_state` (how far each fix has come). Code drops an entry that points at no real message and puts the message's own date in front of the text. The conclusion is asked for in two pieces, the main cause and the answers to the complaint. Code also corrects a year that no message contains.

**Result.** Live data, main writer, `gemini-3.5-flash` as the only judge.

| | 15 December (9 reports) | 17 December (8 reports) |
|---|---|---|
| Expected facts fully stated | 18 / 45 (40%) | **24 / 40 (60%)** |
| Partly stated | 12 (27%) | 14 (35%) |
| Missing | 15 (33%) | **2 (5%)** |
| Sentences fully backed by messages | 151 / 157 (96%) | 194 / 197 (98%) |
| Forbidden conclusions | 1 / 27 | 0 / 24 |
| Key messages cited | 42 / 69 (61%) | 44 / 63 (70%) |
| Promise ledger correct | 36 / 39 | 32 / 35 |
| Time per report, median and longest | 6.0 s, 11.8 s | 8.0 s, 13.7 s |
| Tokens per report, in and out | 5,400 / 1,800 | 5,800 / 2,300 |

**How to read it.**

- **The gain is probably overstated.** The new wording was written while reading reports on these same 9 complaints. There is no unseen set.
- **One report is missing.** Gemini was overloaded and then out of free quota, so the second Finora wording was not written. The ledger row is lower only because of that.
- **6 of the 40 verdicts were settled by reading.** The scorer prints them as "unproven" because the judge joined the date and the sentence of a timeline step into one quote, or gave no quote. The AI assistant that ran this evaluation read those three reports: 3 facts are fully stated and 3 partly, as the judge said. The raw file shows the scorer's own count: 21, 11, 2 and 6 unproven.
- **Four earlier wordings were tried and not kept.** They fully stated 30 of 45, 26 of 45, 26 of 40 and 27 of 45 facts. The first blamed a side issue in 4 places, and the fourth wrote a one-sentence conclusion in most reports.
- **Still open:** the provider's outage notice is not found, the wrong promise tag appears in 1 of 2 Finora reports, and 2 of 8 conclusions carry no source numbers.

Scores and reports: [eval_2026-12-17/](eval_2026-12-17/).

## What was measured

The data is synthetic: 3 projects, 448 messages (112 that matter, 336 noise) and an answer key the app never reads. There are 9 complaints: 3 projects, each worded 3 ways.

| Set | What it is | Reports |
|---|---|---|
| Runs 1 to 3 | Raw messages read by the AI from zero, three separate times | 27 |
| Live data | An exact copy of the database behind the live demo | 9 |
| Backup writer | Live data, written by `openai/gpt-oss-120b` | 9 |

Models: `gemini-3.5-flash-lite` reads the messages and writes the reports, and `bge-m3` does the search embeddings. `gemini-3.5-flash` judged all 45 reports. `gemini-3.8-flash` also judged 21 of them, as a check on the first judge.

## Results

### 1. Reading the messages

| | Run 1 | Run 2 | Run 3 | Live data |
|---|---|---|---|---|
| Important messages wrongly dropped as noise | 0 | 0 | 0 | 0 |
| Noise removed (of 336) | 309 | 313 | 313 | 314 |
| Message type correct, all 448 | 89.1% | 90.2% | 90.2% | 91.3% |
| **Message type correct, the 112 that matter** | **80.4%** | **81.2%** | **81.2%** | **84.8%** |
| Promises found (of 13) | 13 | 13 | 13 | 13 |
| Who promised, and due day (of 13) | 13 | 13 | 13 | 13 |
| Promise status correct (of 13) | 12 | 11 | 12 | 12 |
| Message proving the outcome correct (of 8) | 5 | 3 | 4 | 5 |
| Cause link to the exact message: found / correct | 60% / 61% | 66% / 59% | 64% / 68% | 65% / 58% |

Use the 112-message row for message types: three quarters of the data is noise, which lifts the overall figure. Removing repeated deliveries (21), joining split chat messages (14 of 14) and matching senders (448 of 448) are also all correct, but plain code does those, not AI.

### 2. Finding the evidence

Totals over the 9 complaints.

| | Answer-key labels | Run 1 | Run 2 | Run 3 | Live data |
|---|---|---|---|---|---|
| Required messages found (of 102) | 101 | 97 | 98 | 98 | 98 |
| Misleading messages let in | 0 | 3 | 4 | 3 | 3 |

The search sends about 36 of 149 messages to the writer, which cuts the prompt by 42%.

### 3. The report

| | Runs 1 to 3 | Live data | **Main writer, all 36** | Backup writer (9) |
|---|---|---|---|---|
| Expected facts fully stated | 61 / 135 | 18 / 45 | **79 / 180 (44%)** | 20 / 45 |
| Partly stated | 31 | 12 | **43 (24%)** | 11 |
| Missing | 43 | 15 | **58 (32%)** | 14 |
| Sentences fully backed by messages | 450 / 470 | 151 / 157 | **601 / 627 (96%)** | 193 / 203 (95%) |
| Forbidden conclusions | 2 / 81 | 1 / 27 | **3 / 108** | 2 / 27 |
| Key messages cited | 132 / 207 | 42 / 69 | **174 / 276 (63%)** | 42 / 69 |
| Quotes exact before the code check | 206 / 209 | 62 / 62 | **268 / 271 (99%)** | 86 / 103 (83%) |
| Promise ledger correct | 108 / 117 | 36 / 39 | **144 / 156** | 36 / 39 |

- **Time per report:** median 6.7 s, mean 7.9 s, longest 18.7 s; 31 of 36 under 10 s. Most of the slow ones came while Gemini was overloaded.
- **Size per report:** about 5,300 tokens in and 1,900 out.
- **Citations are 100% valid after the check, by design.** Code removes unknown references and replaces inexact quotes before saving. That does not prove a citation supports its sentence; the "backed by messages" row measures that.

By case, facts fully stated: INV-001 36 of 60, INV-003 31 of 60, **INV-002 12 of 60**.

## Why it misses what it misses

**1. The writer leaves out facts that are not causes.** It is told to build the chain of causes and drop the rest, so what was ruled out and what has since been fixed disappear. Of 58 missing facts, 43 had their deciding message in the prompt. Over 12 reports per case:

| Fact | Fully stated | Message was in the prompt |
|---|---|---|
| INV-002: a test with the provider's own sample ruled out our code | 0 | 12 |
| INV-002: the client approved the screen copy on 9 December | 0 | 10 |
| INV-001: the team built the rule agreed at the time | 0 | 12 |
| INV-003: recovery was only partial by 8 December | 0 | 9 |

**2. One message is never found.** The provider's outage notice (C2-061) was missed in every run. The search reaches it through a cause link to an earlier message, and the AI never created that link. With the answer key's links the search finds it. In runs 2 and 3 and on the live data, this one message is the whole gap between 98 and 101.

**3. One noise message always gets in.** C1-040 is labelled as important in every run, so it reaches all INV-001 reports. No report was seen to blame it.

**4. The answer key is stricter than the reader needs in places.** INV-002's first fact was only ever "partly stated" because reports give the day the failures began but not the time, 08:40. The one ledger mismatch is a promise due 8 December that the client says never arrived: the AI says broken, the key says pending and overdue.

## Defects found by reading the reports

| Defect | Where | Effect |
|---|---|---|
| A timeline step can show the wrong promise record. C1-003 holds two promises, and "UAT by 4 December" is sometimes tagged "due not set; KEPT" | 3 of 12 INV-001 reports by the main writer | States something false. The promise ledger in the same report is right |
| The complaint's wording is repeated as fact, e.g. "month-end close failed" (it was done by hand) | INV-001 variants | Unsupported sentence |
| Production described as unaffected, though no message says so | 1 live-data INV-002 report | Forbidden conclusion |
| A bank-file question, solved on 17 November, blamed for the December delay | 1 main INV-001 report | Forbidden conclusion |
| A late summary blamed on the provider outage | 1 main and 2 backup INV-002 reports | Forbidden conclusion |
| The INV-001 report that was on the live demo listed a bank-file question, solved on 17 November, as a cause, and advised telling the client about 11 December, which was done on 9 December | Written by the backup writer when Gemini returned an error | Fixed on 15 December: replaced by the report described below |

## How far to trust these numbers

- **The judges agree with each other.** On the 21 reports both judged, they gave the same verdict on 95 of 105 facts and 364 of 376 sentences. The second judge is stricter: 43 facts fully stated against 52. Treat 44% as the upper end.
- **Both judges are Gemini models, like the main writer,** so they may share its blind spots. The AI assistant that ran this evaluation read part of the verdicts and every disagreement between the judges. No person has checked them.
- **The judges cannot see the promise records,** only messages. Some correct sentences such as "this promise was broken" were therefore marked partly backed.
- **The counts were recomputed** from the databases and the answer key by a separate script. Two differences came up, both explained. One was a pattern-matching slip in that script. The other is run 2's promise status: the AI split one promise into two rows with different statuses. The stricter count, 11, is reported. The report ledger score accepts either row, so it is slightly generous there.
- **The data is small, synthetic and was used during development.** Expect lower scores on real projects.
- **Differences of 3 facts or fewer between sets of 9 reports are noise:** the three runs scored 22, 20 and 19. The data cannot show that either writer is better at covering facts. The backup is clearly worse at exact quotes.
- **Not scored by the judges:** the suggested actions, corrections made by a person, the reply draft, and the 10 promises the answer key does not list. The drafts were checked by tests and by reading about 15 of them.

## Limits met while measuring

- The free Gemini tier allows 20 requests a day for each judge model, and failed requests count. `gemini-3.8-flash` ran out after 21 reports, which is why the other judge is the main one.
- Gemini returned "overloaded" for 2 of the 38 report attempts. The app then uses the backup writer.
- The backup writer's free tier managed about one report a minute.

## What to fix first

1. ~~Correct or regenerate the live INV-001 report.~~ Done: see "Live demo state".
2. Match a timeline step to the right promise when one message holds several.
3. ~~Ask the writer for two short extra parts, "ruled out" and "where things stand now", then measure again.~~ Done on 17 December: see the update above.
4. Have a person check a sample of the verdicts.

Items 2 and 4 have not been done yet.

## Live demo state (15 December 2026, after the measurements)

The 23 saved reports on the live database were replaced by 3 new ones, one per project, written by `gemini-3.5-flash-lite` with the current code. The 4 earlier reports a person had approved went with them, so the new reports need approving again. The 448 messages and the 23 checked promises were not touched. These 3 reports were read by hand, but they were not scored by the judges, so the tables above do not cover them. `db_dump.json.gz` was rewritten to match.

## Live demo state (17 December 2026)

The three live reports were written again with the 17 December code, all by `gemini-3.5-flash-lite`, and read against the original messages by the AI assistant that ran this evaluation. The judges did not score them.

- **The main writer needed 5 drafts for 3 usable reports.** Two listed a solved side issue as a cause: the bank-file question in INV-001 (solved on 17 November) and the API rate limit in INV-003 (raised by 18 November). The answer key forbids both. The 0 of 24 in the update above is therefore too kind.
- **Gemini was often overloaded (HTTP 503),** so backup models wrote 5 more drafts. They were not kept. One INV-003 draft did not answer whether the material had been deleted.
- **One promise was corrected by a person.** "Send a status update every Tuesday" (INV-001) was recorded as kept, and its only proof was the "all green" email of 1 December. It is now pending. The answer key does not list this promise, so no score shows the error.

`db_dump.json.gz` holds these three reports, not yet approved. The screenshots were taken on a local copy of the same data.

## Files and how to repeat it

The results of 15 December are in [eval_2026-12-15/](eval_2026-12-15/), those of 17 December in [eval_2026-12-17/](eval_2026-12-17/) (`scores.txt` and `runs.zip`):

| File | Content |
|---|---|
| `ingest_run1.txt` to `ingest_run3.txt` | Full scores of runs 1 to 3 |
| `live_data.txt`, `backup_writer.txt` | Full scores of the other two sets |
| `runs.zip` | Every report and verdict from both judges, and the scripts used for the recount |

Use a separate, empty database. `ingest.py --reset` deletes stored messages, and the evaluation briefly writes to the database named in `.env`. To start from zero, also move `.extract_cache/` and `.vocab_cache/` away.

```
psql -d <new database> -f schema.sql
python seed_v2.py
python ingest.py --reset
python embed.py --all
python eval_ingestion.py                          # section 1, no API calls
INVESTIGATOR_MODEL=gemini-3.5-flash-lite JUDGE_MODEL=gemini-3.5-flash python eval_investigation.py --runs my_run.json
python eval_investigation.py --rescore --runs my_run.json    # print the scores again, no API calls
```

In PowerShell, set the two variables first with `$env:NAME = "value"`. If a run stops on an error, add `--resume`.
