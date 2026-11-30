# Concepts

English | [简体中文](zh-CN/concepts.md)

This document explains the concepts in the order a ruling passes through the system, from the moment it is filed to the moment the worker carrying out a task uses it. For command details see the [integration guide](integration-guide.md).

## 1. Receipts and original-wording fragments

A **receipt** is an immutable JSON record, one item per file, stored in the **handoff directory** outside the project's working tree as `requests/<request ID>.json`. The request ID has a fixed format, `YYYYMMDDTHHMMSSZ-<line>-<8 hex digits>`. The time part must match the `time` field converted to UTC, and the line must match `line`. There are four types:

| type | Purpose | Required fields |
|---|---|---|
| ruling | A ruling given by the user in their own words | witness (the person who witnessed it), session, question (the question, verbatim), answer (the answer, verbatim), receipt_relation |
| question | An open question that has no answer yet | question |
| fix / lookup | A correction / a lookup done on someone's behalf | description |

A second submission with the same ID but different content is always refused; a changed receipt must use a new request ID. Submitting a receipt only puts it in the review queue; it does not publish it. "Receiving" (receive) means the party that maintains the documentation checks each receipt and then adds it to the database. **Why keep the original wording**: paraphrase loses quantifiers and conditions. A short answer such as "同意" ("agreed") or "可以" ("fine") must be stored together with the question it answers; otherwise no one can later say what was agreed to.

An **original-wording fragment** is the smallest unit of the coverage check. The script splits the text automatically at punctuation such as full stops, semicolons, commas, enumeration commas (、) and line breaks (configurable through `ledger.fragment_boundary`). Each fragment records its character offset, its original text, and a key made of the offset plus a digest of the original text. The automatic boundaries can only be subdivided further (with `fragment_breaks` in the receipt or with `fragment-breaks.jsonl`); they cannot be erased by manually marking a large span as one unit. Punctuation is not the same as a semantic split; semantics are checked by a person.

## 2. Obligations and exemptions

- **Obligation** (`obligations.jsonl`): a requirement that must be implemented and can be accepted or rejected. It records `id`, the ruling anchor it cites, `ruling` (`r-<last 8 characters of the request ID>`), and `text`.
- **Exemption** (`non-obligations.jsonl`): a record stating that a whole ruling produces no obligation. The only categories are `authorization` (pure authorization), `historical` (historical), and `superseded` (already superseded; `successor` must be given). Every exemption must state a reason.
- **Fragment claim** (`fragment-claims.jsonl`): points a fragment to an obligation (`kind=obligation`; the obligation must cite this ruling's anchor), to an exemption (`kind=exemption`), or explicitly to "no requirement" (`kind=no-requirement`; a reason is required, for example small talk or repetition). A claim is bound to the SHA-256 of the receipt, so it stops matching as soon as the receipt changes.

## 3. How coverage is computed

**Every fragment must be accounted for**; otherwise the check reports "原话片段未覆盖" ("original-wording fragment not covered"). Another fragment under the same ruling anchor being covered does not count for this one. This is exactly what the original project changed from its earlier rule, under which "one obligation citing the anchor counts as coverage": when an original statement containing three requirements had only one of them registered, the old rule counted it as fully covered, while the new rule reports the other two fragments.

Reconciliation (`ledger check`) checks both directions: a receipt without a ledger row ("缺待拆行", "missing to-be-split row") and a ledger row without a receipt ("有台账无收件", "ledger row without receipt"), as well as ledger rows that do not match the projection of the receipt. Two runs on the same input produce byte-identical reports.

The **to-be-split ledger** is written in the same SQLite transaction as the submission: the receipt and its to-be-split row are first secured in the receipts database, and only then is the `requests/` file written. If the process is interrupted midway, the next submission or batch receive fills in the missing part automatically. Getting into the ledger does not depend on anyone registering it afterwards.

## 4. Minor and open items

- **Major / minor**: `--ruling-kind major|minor`, or a subject containing 【次要】 ("minor"). A ruling without a classification is kept as major. Minor rulings may be checked more lightly, but they **must be entered in the ledger**.
- **Open**: an independent question (`type=question`), `--ruling-kind open`, a subject containing 【未决】 ("open"), or a whole sentence that only says "以后再说" ("let's talk later"), "暂缓" ("put on hold"), or "等…再定" ("decide after …"). Open items must carry a **trigger condition** (`trigger`, a named event) or a **review time** (`review_at`, with time zone); both may be given. If neither is given, the default is a review 24 hours after receipt (this is only a check time; it does not presume the date on which the user will decide).
- Trigger events are registered in `question-events.jsonl` with `id`, `at` and `evidence`, by a person who can verify the fact. A trigger of the form `receipt:<request ID>` is satisfied automatically by the corresponding receipt. Items that are past due or triggered but still open keep being reported until a successor ruling is linked with `--resolves <request ID of the original open item>`.

## 5. Relations

There are two layers, each with its own job:

| Layer | File | Role |
|---|---|---|
| Receipt level | `receipt_relation` in the receipt + `receipt-relations.jsonl` (backfill) | Redirects old receipts to the current one in the dispatch attachment |
| Fragment level | `relations.jsonl` | Supersession between fragments in the scope index (the script path) |

Three kinds of relation:

- **Replace (replace)**: the old receipt leaves day-to-day use; lookups of the old receipt or its old terms are redirected to the current receipt, and the old receipt remains available as lineage.
- **Narrow (narrow)**: the new rule applies only within the stated scope (`scope`; at the fragment level, `topics`), and the old receipt stays in force everywhere else. Example: "the loan period for picture books changes to 14 days; other books are unchanged".
- **Supplement (supplement)**: both stay in force and are listed together.

Rules: a new ruling **must declare** its relation explicitly (`new` must also be written out). If the subject or question contains words such as "更正" ("correction"), "改为" ("change to"), or "不再…" ("no longer …") but the ruling is declared `new`, `--confirm-new` must be added to confirm that the old receipts were checked. A relation other than new must list existing old request IDs; its basis (`basis`) must appear word for word in the new receipt's answer; the old receipt's time must not be later than the new one's; relations must not form a cycle; and the same pair of receipts must not carry conflicting declarations.

**Date order, a model's judgment, or an item being left out once are never enough to declare supersession.** For a receipt that contains correction wording but has no registered relation, the attachment only marks the earlier one as "可能已被更正，待核" ("may have been corrected; to be checked") and never hides the earlier receipt on that basis.

## 6. Scope and catalogs

"Finding the old decisions that really matter when a task starts" has two complementary retrieval paths:

1. **Scope index (the script)**: receipts that a person has read are split into fragments. Each fragment records which kinds of deliverable it affects (`kinds`), which topics it concerns (`topics`), and its status (only C/B count as current). Topics have synonym, broader/narrower and path-prefix mappings (`concepts.json`). The task package gives the deliverable, the paths expected to change, the topics and the task ID. The script scores by topic, path and wording (Chinese two- and three-character terms; identifiers both whole and split into segments), handles fragment-level supersession, and returns the current fragments plus leads marked "未整理、待核" ("not yet organized; to be checked"). If only some fragments of a receipt have been split out, the remaining text with real content still counts toward the to-be-checked number.
2. **Mechanical catalog (the "secretary")**: all received rulings (whether organized or not) are compiled mechanically into a catalog with one line per receipt: ID, domain, subject, the question answered, and a short excerpt of the answer; short answers are shown together with their question. The catalog makes no semantic judgments, and a new receipt only appends one line.

**At the current scale, the whole catalog is given at once**: when the catalog's total character count does not exceed a threshold (default 80,000), the whole catalog goes to the matcher in the first round. Only above that is it split into volumes by domain, three volumes are pre-selected by wording, and the matcher may ask to read further volumes. Measurements in the original project showed that pre-selecting volumes blocks items that should have been given (see [design notes](design-notes.md)), so pre-selection is only a fallback for when the scale grows.

## 7. Two-tier matching and caps

The matcher (called the "secretary" in the original project, run on a small model) reads a plain-text request and answers "which receipts might change this piece of work". It returns only receipt IDs, in two tiers:

- **must (must read)**: if I skip it, I may get a specific operation wrong or miss an acceptance item; ordered from greatest to least impact.
- **maybe (possibly relevant)**: worth looking at, but unclear whether it would change the approach.

Neither tier has a minimum count, and both may be empty. Each tier has a default cap of 12; anything above it is **truncated, not refused**, and the cut IDs are recorded in the attachment's `omitted`. The script checks each ID: IDs that do not exist or were not provided in this round are **only removed, with the reason recorded**; an ID whose only error is the timestamp and whose hash part matches exactly one receipt is marked "疑似抄写错误" ("suspected copying error"), and the correct ID is **never filled in**. The result is refused only when all IDs are invalid. A malformed result, a refusal, or a process that ends without a result is recorded as "未完成" ("incomplete") and automatically rerun once; if it still fails, a "匹配待办" ("matching pending") attachment is produced, and by default the dispatch is not released. A failure is never recorded as zero selected items.

The matcher's IDs only decide "which material is worth reading": the text itself is always read by the script from the fixed receipts, relations are always applied as registered, and the result is merged with the fragments the script obtained from the scope index (deduplicated by receipt, keeping each channel's own reason for the hit).

## 8. Dispatch attachment and first screen

The dispatch attachment produced by `finish` (`attachments/<sha256>.json`) contains: the verbatim original wording of current fragments, the questions they answer and a receipt digest; for receipts not yet split, the subject, question and full text, marked "相关原件，适用范围或沿革待核" ("related receipt; scope or lineage to be checked"); filtered-out old receipts and their successors; lineage notes; the raw selections from both tiers and the removal records; matching metadata (instruction version and digest, catalog version, model); and a `relevance_template` for the report back.

The **first screen** holds only the must-read list, made of the must items merged with requirements the script has verified. Its first line reads "必读共 N 条，本页 K 条" ("N must-read items in total, K on this page"). Each page holds at most 6 items (`matching.page`) and at most 1,400 characters in total (`brief.max_chars`). maybe items stay only in the attachment's reference section. Generating the attachment, delivering it and receiving it do not count as "read"; the system never produces a "all must-read items read" statement.

`seal` appends the attachment path, SHA-256 and first screen to the end of the dispatch text (with the `[收尾相关性 v1]` ("close-out relevance v1") marker) and produces the final dispatch order. Sending after the dispatch order, and checking authorization, belong to the project's own channel.

The optional **handling ledger** records "who is handling this matching" as state: the primary handler claims it; a fallback handler takes over with a stated reason, and each takeover increments the generation by one. Only a result submitted by the current handler under the current generation is used; results from older generations are recorded as "迟到结果" ("stale result"). At seal time the digests of the final text and attachment are registered and checked item by item before sending, to prevent the text being changed or the attachment swapped after sealing. A worker line can use `dispatch read-back` to re-read the attachment and leave a return receipt. This only proves that the attachment is readable and belongs to this order; it still does not count as "read".

## 9. After-the-fact relevance labels and the statistics table

In the final report, the worker gives a label for **every item** in the attachment's `required_reading`: "用上了" ("used"), "相关但没改变做法" ("relevant but didn't change the approach"), or "不相关" ("not relevant"). `missing` is required (it may be empty) and lists IDs of receipts that should have come with the order but did not; `maybe_used` is optional. Missing labels, extra labels, duplicate labels, invalid values, and overlap between missing items and items already given are all sent back before entry into the ledger; the same report submitted twice is recorded once.

At entry, the original attachment is located by the attachment path and digest in the dispatch text (the worker's own account is not trusted), and each item is classified as "仅秘书" ("secretary only"), "仅脚本" ("script only") or "两者都有" ("both"). `review table` summarizes read-only into a Markdown table: the share of "用上了" ("used") per order, per task, per domain and per instruction version; the share of "不相关" ("not relevant") per instruction version and per UTC week, with the difference between the most recent week and the weeks before; and missing items sorted by the number of orders that mention them, so that a reviewer can confirm them and add them to the held-out questions.

**Labels go into statistics only**: a single "不相关" ("not relevant") does not change a ruling's force, its relations, retrieval weights or the must-read scope. The table has no pass threshold.

## 10. Held-out blind tests

The effectiveness of retrieval and matching can only be judged against **answers written in advance**: each task package marks the receipts that must be seen, those that are optional, those that must not be treated as current requirements, and the verbatim quotations. The answers come in two sets:

- **Tuning questions**: given to the implementer for tuning the ranking;
- **Held-out questions**: kept privately by the question author, not visible to the implementer, and scored only on a fixed commit.

`score.py` gives a strict score, which requires the same receipt and an identical verbatim span, and a relaxed score, which requires the same receipt and overlapping spans. Both use one-to-one matching (one long quotation cannot score for several answers). `catalog.evaluate` locates, step by step, where a must-see item was lost: not given by pre-selection, given but not selected, filtered by the script, left out of the brief, or pushed past the first page. The lesson from the original project is that scores on tuning questions do not represent generalization (see [design notes](design-notes.md)).

## 11. Orphan module check

On a fixed commit, static reachability is computed from the registered entry points (`inventory.jsonl`): Python follows AST import edges, and documents follow Markdown/HTML links. Anything not reached from an entry point and not registered in `module-dispositions.jsonl` as "暂存" ("parked"), "试验" ("experimental") or "已废弃" ("deprecated") is listed as an **orphan candidate**.

As long as the reachability graph still has an unclosed edge (dynamic import, unknown module, dynamic address, …), unvisited objects are all recorded as **unknown** and are not judged orphans; only a closed static graph allows a "no path" conclusion. Edges that cannot be resolved automatically can have their targets registered in `edge-resolutions.jsonl`; each must cite the Git object ID of the file that justifies it, and is used only if it hits within the reachability graph. Links whose concrete address does not exist in the fixed tree are listed separately under `broken_links`.

## 12. Blocking switch

`enforce_domains` in `intake-policy.json` is empty by default: the gate only reports. The `preview` in the report lists, per domain, "what would be blocked if this were turned on now". Once a domain is turned on, submissions (including new items in the current order) and the start-of-task brief are pre-checked for that domain, and **blocking happens only on established facts**: uncovered fragments, open items that are past due or triggered, and ledger/source mismatches. Soft quality reminders (such as a major ruling not yet assigned to an obligation) and orphan candidates never take part in blocking.

The original project's convention was that a domain is turned on only after its backlog has been cleared and the user has separately approved it. The switch is a file, and turning it on should itself go through the project's approval process.
