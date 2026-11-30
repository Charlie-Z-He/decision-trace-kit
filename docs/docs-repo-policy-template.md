# Documentation repository policy template

English | [简体中文](zh-CN/docs-repo-policy-template.md)

This document is the **documentation repository maintenance policy** that goes with the toolkit. It was compiled from the parts of the original project's documentation repository governance rules that are not tied to that specific project. A new project can copy it whole into its own documentation repository (for example `governance/documentation-policy.md`) and replace the content in square brackets with its own. The policy is itself a rule: changes to it must state a reason, and audit or provenance requirements must not be quietly dropped.

## 1. Entry points and precedence

- When taking over, read this file first, then the project's execution rules (such as `AGENTS.md`), `README.md` and the decision index.
- When rules conflict: follow the latest explicit user decision; within the same effective version, the authoritative topic document that the decision index points to prevails. If a conflict cannot be resolved, register it as an issue; **do not pick whichever version is convenient to implement**. Do not change confirmed rules under the pretext of tidying up.

## 2. Record the discussion; do not copy the chat

- Record the goals, constraints, decisions, rationale, key rejected alternatives, open questions and acceptance evidence that affect the project; leave out pleasantries, repeated explanations and step-by-step tool logs.
- After a discussion with substantive changes, updating the affected topic documents and the decision index is enough; do not automatically create "meeting minutes" or "summary of this round".
- The chat is the operating entry point, the repository is the only authoritative record, and a dashboard is only a projection with sources; when a projection is missing or conflicts, show "unknown / to be checked", and do not infer from numbering or time order.

## 3. Status has two axes, which must not be mixed

| Decision status | Meaning |
|---|---|
| C | Confirmed by the user |
| B | Execution baseline locked in by authorized design work (not confirmed item by item by the user) |
| P | Proposal not yet converged |
| Q | To be discussed / to be researched |
| S | Superseded |

Evidence status is listed separately: not implemented, verified by design calculation, implemented and tested, released. Neither C nor B means tests have passed. Only the user's latest confirmation can raise P/B to C; an example number given by the assistant must never be silently upgraded into the user's wish; when a Q is closed, state where it went.

The `state` of fragments in the toolkit uses the same letters; the scope index treats only C/B as current.

## 4. Single source of truth and document responsibilities

| Document | Keeps | Should not pile up |
|---|---|---|
| README | Current phase, short goals, reading entry points | Full requirements, history logs |
| Execution rules | Safety rules, collaboration boundaries | Repeating every design rule |
| Decision index | Stable IDs, status, short rationale, links to authoritative topic documents, active issues | Full arguments and specifications |
| Topic specifications | Currently valid behavior, boundaries, interfaces, acceptance | Full text of old versions, chat |
| Acceptance records | Method, version, inputs, results, limitations | Huge raw output, claims of passing for things not run |

Each rule or parameter has exactly one authoritative location; other places link to it. A new file must have its own responsibility and an entry link; new directories and empty placeholder files are not progress.

## 5. Size control

- A single document over about 300 lines or 12,000 characters triggers a tidy-up review (a review line, not a mandatory split quota); prefer deduplication and shortening.
- Keep the top-level reading entry points to about 10 items or fewer.
- The decision index keeps only the current short index, active issues, and a summary of at most the 10 most recent meaningful changes.
- At each milestone, check for duplicated topics, isolated files, stale status, empty directories, broken links and reports with no readers (the orphan check can help).
- Do not judge knowledge coverage by word count; do not drop causality, interface boundaries, evidence provenance or open risks for the sake of compression.

## 6. Update order and keeping implementation in sync

Order of changes: identify the source and status → update the authoritative topic document → update the decision/issue index → update necessary entry points → check links and contradictions → report what changed and the scope of verification.

Changes to interfaces, parameters or stored data are synced to the corresponding contract and acceptance conditions; if a specification turns out to be infeasible during implementation, record the deviation and revise the baseline, rather than letting the code and the documents say different things for a long time. Local test results are not upgraded to "verified for the whole project". Content not yet committed cannot be treated as backed up by Git.

## 7. Ruling receipts

- **One item, one file**: each ruling from the user is filed as one receipt (`dtk submit`), keeping the question and the answer word for word and stating who witnessed it. A short answer must include the question it answers.
- **Receipt before acceptance**: when a worker line witnesses a new ruling, it files the receipt first and only records the request ID in the branch; if a branch submitted for acceptance shows signs of a witnessed ruling without a matching request ID, close-out refuses it (`dtk witness-check`).
- **Explicit lineage**: each new ruling declares its relation to older receipts (new item, replace, narrow, supplement); one that contains correction wording but is declared a new item must be reviewed and confirmed. Receipts received before declarations became mandatory are registered as pre-cutover receipts by fixed ID and digest of the original bytes, and keep only a to-be-reviewed status; a receipt whose bytes changed under the same ID does not get pre-cutover treatment; lineage is backfilled by someone familiar with the original rulings, who files a separate list with word-for-word evidence, and the receipts themselves are not rewritten.
- **Search before asking**: before asking the user a question, search the ruling list and question aliases (`dtk search`), bring the existing entries, and say whether this time it continues, supplements or modifies them; on filing, merge it into the original entry.
- A receipt only enters the to-be-reviewed queue; formal effect depends on the maintainer's semantic review and publication. The first handling has a deadline (by default 15 minutes for urgent, 2 hours for normal), and overdue items are flagged in the to-do list.

## 8. Splitting and coverage

- The original wording of each ruling is assigned, fragment by fragment, to obligations, exemptions or "no requirement" (with a reason); "referenced somewhere, so it counts as covered" is not accepted.
- Rulings about authorization, cross-domain hard constraints, or with ambiguous replacement are split independently by two people and then compared; the rest are split by one person with spot checks.
- Work through the backlog in batches according to the task packages about to start, 10–20 items per batch, filling in fragments, applicable scope, replacement relations, obligations and open questions in a single reading; receipts not yet organized still go into the catalog mechanically and are not hidden.

## 9. Four considerations for design and tasks

From start of work and design review through independent acceptance, record one line on applicable scope and trade-offs for each item; where there is no evidence, write "to be tested"; where it does not apply, give the reason:

1. **Generalization**: first check existing frameworks and definitions, and state which parts can be reused and where the boundaries are.
2. **Parallelism and determinism**: what is read-only, what can be partitioned, what must be coordinated; the scope within which results are equivalent.
3. **Maintainability**: how ownership, contracts and versions are located; the impact and rollback of a single change or failure.
4. **Performance at scale**: actual or planned test load, environment and evidence; distinguish bounded samples from operating targets.

Before proposing, check existing systems and interfaces, and record in the task card the entry points and versions checked; "no dependencies" also needs a stated basis.

## 10. Assess issue severity first in each round

At the start of each round, check the remaining list and the purpose of this round. When a new issue comes up, leave one line in the task or delivery record: "issue | level | fix / record as limitation / defer | reason":

| Level | Handling in this round |
|---|---|
| Blocking right now | Fix it or report the blocker |
| Affects correctness but does not block the current milestone | Depending on impact, fix it, record it as a limitation, or schedule it as a definite follow-up |
| Marginal precision, duplicate evidence or form | Once required coverage is satisfied, record as a limitation or defer |

Required formal acceptance and fixed evidence chains are still checked against the original release conditions.

## 11. Multi-party collaboration and delivery checks

- A task declares the topic documents it is responsible for and the scope it may edit; shared contracts across topics are coordinated by the integration owner; parallel tasks do not each add duplicate rule entry points.
- Check on every documentation delivery: both status axes are clear; there is a single authoritative location; links work; plans are not written up as implemented; resolved issues are closed at the same time; external evidence or safety constraints were not changed along the way.
- Acceptance is bound to a fixed commit; a chat report or file change alone does not change a formal acceptance conclusion.

## 12. Large evidence

Failure records, fixed inputs, reproduction steps and the applicable commit must be kept; large raw files become separate attachments with SHA-256, and the current tree keeps the conclusions, a small amount of necessary evidence and a per-file hash index. Archive first, verify each file and confirm it can be retrieved, then remove it from the current tree; only append commits, never rewrite history.
