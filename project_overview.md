# Product Brief: The Investigator – Customer Escalation Intelligence Platform

## 1. Project Overview

Build a web application called **The Investigator**, a Customer Success investigation tool designed to help Customer Success teams investigate customer escalations by consolidating fragmented information from multiple communication sources, including emails, chats, and support tickets.

The core business problem is that when a customer escalates an issue, the Customer Success team must manually investigate historical communications to understand:

- Who did what?
- When did each event happen?
- What was communicated or agreed upon?
- What commitments were made?
- What went wrong?
- Which issues remain unresolved?

Because information is scattered across different systems, reconstructing the complete project history can take several days, delaying customer responses.

Our goal is to transform this manual investigation process into a centralized, structured, and evidence-based workflow.

## 2. Product Vision

The Investigator should function as a centralized investigation workspace where users can select a customer project and immediately understand its history, current situation, commitments, and unresolved issues.

The application should not simply be another AI chatbot that answers questions about documents.

Its primary value is to:
1. Consolidate information from multiple communication sources.
2. Reconstruct a chronological history of project activities.
3. Extract important events, participants, commitments, and issues.
4. Identify inconsistencies, missed commitments, and unresolved problems.
5. Provide traceable evidence for every important finding.
6. Generate actionable investigation reports for Customer Success teams.

**Core product principles: Visibility, Traceability, and Actionability.**

## 3. Target Users

Primary users: Customer Success Managers and Customer Success team members.

Their primary needs are:
- Quickly understand the history of a customer project.
- Investigate customer complaints and escalations.
- Identify responsible stakeholders and previous commitments.
- Verify information against original communications.
- Prepare accurate responses and follow-up actions.

The UI should prioritize usability and information clarity over technical complexity.

## 4. Main Application Workflow

The expected user journey is:

1. Open the application.
2. View a dashboard containing available customer projects.
3. Select a project requiring investigation.
4. Review its overall situation through an investigation overview.
5. Explore the chronological timeline of historical events.
6. Inspect original evidence from emails, chats, and tickets.
7. Review commitments, unresolved issues, and potential inconsistencies.
8. Generate an investigation report.

## 5. Core Application Modules

### Module A – Project Dashboard

Purpose: Provide a centralized entry point for customer projects.

Display:
- Project name.
- Customer name.
- Project status.
- Escalation status.
- Last activity.
- Number of unresolved issues.

Include search and filtering capabilities.

### Module B – Investigation Overview

Purpose: Give users a quick understanding of the selected project.

Display:
- Project summary.
- Current situation.
- Main escalation reason.
- Key historical events.
- Current blockers.
- Outstanding commitments.
- Unresolved issues.

Include summary metrics such as:
- Total events.
- Total commitments.
- Unresolved issues.
- Overdue commitments.

### Module C – Timeline & Evidence

Purpose: Reconstruct the complete history of a project.

Display events in chronological order.

Each event should contain:
- Timestamp.
- Actor / participant.
- Event type.
- Event description.
- Source type (Email, Chat, Ticket).
- Reference to the original source.

When users select an event, they should be able to inspect its supporting evidence, including the original message or ticket content.

The timeline is one of the most important features of the application.

### Module D – Commitments & Issues

Purpose: Help users understand what was promised and what went wrong.

Commitments should contain:
- Commitment description.
- Responsible person.
- Creation date.
- Deadline.
- Current status.
- Supporting evidence.

Issues should contain:
- Issue description.
- First reported date.
- Latest update.
- Responsible stakeholder, if identifiable.
- Current status.
- Supporting evidence.

Potential statuses include:
- Pending.
- In Progress.
- Completed.
- Overdue.
- Unverified.

Do not assume a commitment was completed merely because a deadline passed.

### Module E – Investigation Report

Purpose: Produce a structured summary of the investigation.

The report should answer:

1. What happened?
2. Who was involved?
3. What was promised?
4. What was delivered?
5. What went wrong?
6. What remains unresolved?
7. What actions should be taken next?

Allow users to review and export the report.

### Module F – Ask Investigator (Supporting Feature)

Provide a conversational interface where users can ask questions about a selected project.

Example questions:
- Who promised to resolve the issue?
- What was the original delivery deadline?
- Why did the customer escalate?
- Were there conflicting statements?
- Which actions are still pending?

Answers must reference supporting evidence so users can verify the information.

This feature should complement the investigation workspace, not replace the timeline and structured findings.

## 6. AI and Data Reliability Requirements

AI should assist with information extraction, classification, summarization, and investigation.

However, reliability is more important than generating sophisticated AI responses.

Follow these principles:

- Preserve references to original source records.
- Distinguish extracted facts from AI-generated interpretations.
- Do not fabricate missing information.
- Do not infer responsibility without supporting evidence.
- Identify conflicting information rather than silently resolving it.
- Represent missing or uncertain information explicitly.
- Ensure that important findings can be traced back to their original sources.

Every important AI-generated finding should be verifiable.

## 7. MVP Scope and Priorities

Prioritize the following features:

**P1 – Essential**
- Project Dashboard.
- Investigation Overview.
- Chronological Timeline.
- Evidence Detail.
- Commitments Tracker.
- Unresolved Issues.

**P2 – Additional**
- Ask Investigator.
- Investigation Report.
- Report Export.

**P3 – Future Enhancements**
- Authentication and role-based access control.
- Advanced analytics.
- Automated notifications.
- Integration with external CRM and communication platforms.

Do not over-engineer the initial implementation.

## 8. UI/UX Direction

Build a clean, modern enterprise SaaS interface.

Design principles:
- Professional and minimal visual language.
- Clear information hierarchy.
- Easy navigation between projects and investigation modules.
- Timeline-oriented presentation.
- Readable tables and structured data.
- Clear status indicators.
- Evidence should be easily accessible.
- Avoid unnecessary animations and decorative elements.

Suggested navigation:

- Dashboard
- Projects
- Investigation Overview
- Timeline
- Evidence
- Findings & Commitments
- Investigation Report
- Data Sources
- Settings

The application should feel like a professional investigation workspace rather than a generic chatbot interface.

## 9. Expected Outcome

The final product should demonstrate how a Customer Success team can investigate a customer escalation without manually searching through multiple communication channels.

A user should be able to select a project, understand its history, identify important commitments and unresolved issues, verify findings against original evidence, and produce a structured investigation report.

The ultimate success criterion is:

**Can The Investigator help a Customer Success team understand what happened throughout a project, why the escalation occurred, and what needs to happen next — in minutes instead of days?**

## 10. Instructions to the Development Agent

Treat this document as the product vision and business requirements.

Before implementation:

1. Understand the business problem and intended user workflow.
2. Inspect the existing project structure and available datasets.
3. Identify the data entities and relationships required by the application.
4. Map each data entity to its corresponding UI module.
5. Propose a suitable technical architecture and implementation plan.
6. Identify assumptions, missing information, and potential limitations.

Do not immediately introduce unnecessary technologies or complex multi-agent architectures.

Make technical decisions based on the actual requirements and available data.

Prioritize a functional end-to-end MVP with reliable data processing, traceable evidence, and a clear user experience.

The final application must demonstrate the complete workflow, from project selection to investigation findings and reporting.