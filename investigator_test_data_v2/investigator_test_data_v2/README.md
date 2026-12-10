# THE INVESTIGATOR - Synthetic Incident Dataset v2

Dataset id: `investigator_incident_cases_v2` | Reference date: `2026-12-10` (fixed; never use the machine clock)
Schema target: Database Schema & Workflow Architecture v2.0 (PostgreSQL 16+, pgvector, JSONB). No schema changes are required.

## What is in the box

| Path | Purpose |
|---|---|
| `seed/projects.json`, `actors.json`, `actor_identities.json`, `commitments.json`, `events.jsonl` | Normalized records, i.e. the expected output of ingestion and the seed for retrieval tests. |
| `raw_inputs/raw_inputs.jsonl` | Unlabelled channel deliveries (email, Slack-style chat, Jira-style ticket, meeting notes) for the Day-3 extractors. Includes duplicate webhook deliveries and fragmented chat messages. |
| `queries/escalations.json` | Escalation inputs (`complaint_text` plus two client-vocabulary variants per project). |
| `evaluation/ground_truth.json` | Labels, root causes, causal chains, expected commitments and retrieval expectations. Evaluation only. |
| `tools/validate_dataset.py` | Re-checks all integrity and schema constraints (`python tools/validate_dataset.py`). |

## Size and mix

3 projects, 21 actors, 448 events (149 / 149 / 150), 483 raw deliveries, 13 commitments.
Per case: 37-38 signal events, 112 noise events (74.7%-75.2%), of which 21 are hard-negative noise.
Noise is exactly the events with `event_type = CHATTER` / `is_noise = true`. Overall signal: 46 email, 42 chat, 16 ticket, 8 meeting notes.

## The three cases (all internal: client escalates, team investigates; no third-party actor)

| Case | Project | Scenario |
|---|---|---|
| INV-001 | Payment Reconciliation Dashboard (Finora) | Deadline missed after requirement misalignment: refunds excluded (AC-7, 5 Nov), then required netted (25 Nov). Impact estimate recorded internally but not shared; "all green" sent 1 Dec; revised timeline never sent. |
| INV-002 | Payment Gateway Integration (PayNova) | Third-party technical failure: provider sandbox 503/timeouts from 19 Nov. The provider is never an actor; its support replies and advisory appear only as relayed text by internal staff. Includes a disproved internal hypothesis (signing change). |
| INV-003 | Enterprise CRM Migration (Northstar) | Staff departure: handover artifacts not found (personal Confluence draft, local decision log on a returned laptop, vault entry still in the leaver's name). The client alleges deletion; the evidence supports a handover gap, not deletion. |

## What changed from v1 (and why)

1. **Ticket channel has signal.** 16 signal ticket events (design decision, change request, blockers, estimates, recovery) with Jira-style keys, comment and transition ids, status changes.
2. **Harder noise.** 21 hard negatives per case that share vocabulary with the incident (refund, sandbox, 503, handover, deadline, scope...) but are unrelated. They are listed in `hard_negative_fixture_ids` and must not be retrieved.
3. **Larger.** About 150 events per case, so the prefilter has something to reduce toward the 15-30 event target.
4. **Messy inputs.** Emails carry greetings, signatures and quoted replies; forwarded provider text; 14 signal chat events are split into two consecutive messages (merge expected); 21 duplicate deliveries (`delivery_attempt = 2`) test the UNIQUE/UPSERT path.
5. **Native ids.** `external_event_id` follows source formats (email Message-ID, Slack `ts`, `KEY-n:kind-id`, meeting id). `fixture_id` (e.g. `C1-017`) is a neutral, chronological reference key and carries no label.
6. **Identity resolution is testable.** Events carry the raw `actor_handle`; each internal actor has EMAIL, CHAT, TICKET and MEETING_NOTE identities, with extra aliases (a second Slack handle, a work alias, a personal email used after leaving). `actor_full_name` in `events.jsonl` is the expected resolution result.
7. **Escalation inputs and complaints.** 14 COMPLAINT events plus `queries/escalations.json`.
8. **Case 1 has a baseline deadline** (commitment from the kickoff email) so "late" is measured against an original date.
9. **Realism.** No weekend events, business hours (UTC+7 converted to UTC), the leaver has no events after his last day except from his personal address, and extraction confidence varies.
10. **Deeper causal chains.** Every case has `parent_fixture_id` chains of 3 to 8 linked events (listed in `causal_chains_fixture_ids`); a one-hop parent join will miss the upstream events.
11. **Commitment states.** Mix of DELAYED, BROKEN, PENDING-and-overdue (INV-002, INV-003), and PENDING-not-yet-due controls (all cases). Statuses are consistent with the reference date.

## Test modes

- **Retrieval / investigation:** import `seed/`, generate embeddings (`VECTOR(1536)`; none are provided), run the CTE with `queries/escalations.json`, compare with `retrieval_expectations` and `expected_findings`.
- **Extractor (Day 3):** feed `raw_inputs.jsonl` only, never `events.jsonl`. Compare predicted `event_type`, `is_noise`, actor resolution and summary against `events.jsonl` / ground truth. Deduplicate on `(project, channel, external_event_id)` and merge fragments (`merged_message_ids` in `source_raw`).
- **Import:** insert projects, actors, identities; resolve `actor_handle` through `actor_identities`; insert events chronologically and resolve `parent_fixture_id`; insert commitments (`source_fixture_id`, `resolution_fixture_id`).

## Important notes and limits

- All content is synthetic (written for this dataset, not model output). `raw_payload.extraction_meta` values are placeholders (`extractor_model` names are labels only), not real telemetry; do not use them to tune prompts.
- `expected_silence_findings_cte_step4` is derived mechanically by the CTE's step-4 rule applied to the non-noise timeline. Unanswered-message omissions are described separately in each case's `omissions`.
- Evidence limits are encoded in `must_not_conclude` (INV-002: production impact is not established; INV-003: no evidence of intentional deletion).
- Validated with the included Python checks (enums, uniqueness, foreign-key logic, identity resolution, weekday, parent ordering, commitment/ground-truth consistency). Not executed against a live PostgreSQL instance.
