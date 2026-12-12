# Cause links between messages

A cause link (`events.parent_event_id`) says that a message is a reply to, follow-up of, or effect of one earlier message. **It is an AI guess, not a recorded fact.** Retrieval follows these links to pull upstream messages into an investigation.

## How a link is made

Both passes run in `ingest.py`.

| Pass | What the model sees | Function |
|---|---|---|
| 1 | Up to 25 messages from one channel, plus a one-line history of earlier messages | `extract` |
| 2 | All non-noise messages of one project, each cut to 200 characters | `link_project` |

The code drops a link whose parent is not earlier than its child (`extract`, `guard`). Where both passes propose a parent, **Pass 1 wins**. Pass 2 only fills messages that have none. Noise messages keep their Pass 1 link; search ignores them.

## The two labels

The source-message panel shows the linked earlier message with one of these labels.

| Label | Meaning | Stored as |
|---|---|---|
| Likely cause | Both passes chose the same parent | `raw_payload.link_agreed = true` |
| Possible cause | Only one pass chose it, or they disagreed | No flag |

The label changes nothing about retrieval: every link is still followed.

`link_project` writes the flag during ingestion. Re-ingesting a message rebuilds `raw_payload`, which clears its old flag first. `seed_v2.py` writes no flag, so seeded links show as "Possible cause". The data already in the demo database was flagged on 12 December 2026 by replaying the cached model answers (47 of 106 links); no parent or promise status changed.

## Measured quality

Measured on the three synthetic demo projects, with links extracted by `gemini-3.5-flash-lite`, against `seed/events.jsonl`.

| Set of links | Links | Exact parent correct | Unrelated |
|---|---|---|---|
| All | 106 | 57.5% | 9 |
| Likely cause | 47 | 83.0% | 0 |
| Possible cause (the rest) | 59 | 37.3% | 9 |

- Exact recall over all links is 64.9% (61 of 94).
- "Unrelated" means the chosen message is not an earlier cause in the gold chain, not in the same thread and shares no tag.
- A looser score (same thread or topic) gives 91.5%, but a randomly picked earlier message scores 29.6% on it, so do not quote it alone. Counting exact, earlier cause or same thread gives 73.6%.
- All 13 links on noise messages miss the exact parent.

Run `python eval_ingestion.py` for both scores.

## Changes tried and not adopted

| Idea | Result |
|---|---|
| Let Pass 2 override Pass 1 | Worse: 54.7% exact precision, 61.7% recall |
| Use only one pass | Pass 1 alone: 59.1% / 58.5%. Pass 2 alone: 63.6% / 52.1% |
| Keep only agreed links | 83.0% precision, but recall falls to 41.5%. Used as a label instead |
| Offer the model only 5 or 8 candidate parents | No clear gain. With 5: worse. With 8: more correct parents, twice as many unrelated links (non-noise messages only) |

## Limits

- The numbers come from one synthetic dataset and one model. Measure again on real data before relying on "Likely cause".
- Both passes use the same model, so they can agree on the same mistake.
- A person cannot yet confirm or correct a link in the UI.
