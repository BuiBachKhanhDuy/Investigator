# Business fit and the way to production

What the tool changes for the business, what is measured and what is assumed, and what a real rollout needs. The short version is in the [README](../README.md).

## 1. Fit for the business problem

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

## 2. From demo to production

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
