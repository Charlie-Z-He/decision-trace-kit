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

## 13. The formal-clause route (optional second route)

**What it solves.** The catalog described in sections 6–7 lists receipts: rulings as they were made. A long-running project also has older rulings that have already been consolidated into clause documents. Those clauses are not receipts, so the receipt catalog never offers them to the matcher, and a worker can miss a long-standing rule. The formal-clause route reads them in the same dispatch, side by side with the receipt route (called the "recent-ruling route" below).

It is off by default. Set `clauses.dir` in the config to a folder holding your clause data (see the [integration guide](integration-guide.md#formal-clause-data)). When it is set, every dispatch order produces **two requests under one claim**: the recent-ruling request, unchanged, and a clause reading request at `run-N/clauses/request.txt` with its result at `run-N/clauses/result.json`.

**How the clause list is built (script, no model).**

- The task package's tags come from its `tags` field. If there is none, the `topics` text is matched against the names and synonyms in `vocabulary.json`. Each path in `paths` adds the module tags whose glob `paths` it matches. If the package ends up with no concept (`c.*`) or module (`m.*`) tag, `dispatch start` refuses the order and leaves no request files behind, so this route cannot silently degrade into "standing clauses only".
- Clauses are ranked by IDF-weighted tag hits: a rarer tag counts for more. Tags one hop away through a concept's `related` list (adjacent concepts) count at half weight. The top `clauses.top` (default 150) go into the list, plus the **standing** clauses tagged with the deliverable itself (`d.<deliverable>`), grouped by domain. Each row carries the question the clause originally answered and the verbatim quotes, when `questions.jsonl` has them.
- The matcher reads that list and returns `{"must":[…],"maybe":[…]}`. This route has **its own caps** (`clauses.limits`, default 12 and 12), separate from `matching.limits`, so clauses do not take places from receipts.

**Validation and relations.** IDs that are not in this list are removed with a reason. An ID of a superseded clause is redirected to its successor (through `successors` or `redirects.jsonl`) when the successor is in the list. Over-cap items are truncated, not refused; if every ID is invalid, the result is refused. Registered receipt → clause corrections (`relations.jsonl`) are then applied: `replace` drops the clause and lists the newer receipt in the same tier; `narrow` and `supplement` keep the clause with a note and also list the receipt.

**One attachment, one first screen.** Both routes merge into the same attachment. The first line reads "必读共 N 条（近期裁定 a、正式条款 b），本页 K 条" ("N must-read items: a recent rulings, b formal clauses; K on this page"). Must-read items are ordered major → ungraded → minor, with recent rulings first within a grade. A receipt's grade comes from the major/minor marker at the start of its subject; a clause's grade comes from `grades.jsonl`. At `seal`, ungraded clauses that made it into the must-read list are written to `ungraded-clauses.json` for the maintainers to grade. This does not block sending.

**Failure and retry, per route.** Each route is checked on its own. If either one is missing a result or fails, the order is rerun once with byte-identical requests, and **only the failed route runs again**; the other keeps its first-round result. If the clause route still fails, the order still goes out: the first screen says "正式条款匹配待办" ("formal-clause matching pending"), and `clause_selection.lookup` lists the script's lookup results marked unread (not must-read, no relevance label required). If the recent-ruling route fails, the order stays "matching pending" and is not released, as before.

**A rule both routes share.** When the whole catalog has already been given (`全目录`, "full catalog"), the matcher must hand in IDs in the same round. If it asks for more volumes anyway (`{"request_books":[…]}`), the round ends as "未完成" ("incomplete") with `retryable: true` and the reason "全目录已提供，仍请求加读" ("full catalog already given, still asked for more"), and the normal single rerun applies.

**After the fact.** Each must-read item carries `origin` (近期裁定 / 正式条款, recent ruling / formal clause) and `grade`, fixed at seal time. Reports may label clause anchors (`<path>#<id>`) as well as receipt IDs. `review table` adds totals by origin × grade, per-order rows by origin × grade, and missing items by origin.

**Try it.** `python -B examples/library/drill.py` runs both routes on the fictional community library: two orders with clauses on the first screen, a handling-ledger order that submits both results at once, an order whose clause route fails twice and is still released with the "pending" flag, and a package with no usable tag that is refused before any file is written.

**Limits.** The route is only as good as your tags and vocabulary: the kit ships no tooling for labelling clauses, and you prepare `clauses.jsonl` and the side files yourself. The drill's matcher is the deterministic lexical `FakeMatcher`, so its picks say nothing about a real model's recall. The clause catalog is read at `dispatch start` and fixed into the request; later edits do not change an order already in flight.

## 14. Mechanism concepts and evidence review (library API)

**What it solves.** Some requirements are tied to a mechanism, such as "loans" or "opening hours", rather than to a topic. They must reach every task that touches that mechanism whatever the matcher picks, and at acceptance you need to know, criterion by criterion, whether each one was **proven**, **explained as not applicable**, or is **still unproven**. `dtk.concepts` does both deterministically. It is a library API only: there is no CLI command, and `dispatch` does not call it, so you wire it into your own flow.

**Select.** `select(package, groups, *, replaced=None)` takes your own mechanism registry:

- `groups`: `[{name, paths: [glob], products: [...], concepts: [{anchor, criterion, condition, status, stage_terms?, probe?}]}]`. A concept whose `status` is "停用" ("disabled"), or for which `replaced(anchor)` returns true, is skipped.
- The package fields it reads: `mechanisms`, `adjacent_mechanisms`, `paths`, `products`, `deliverable`, `required_concept_anchors`, `stage`.

A mechanism is considered when it is declared, adjacent, hit by a changed path, or shares a product with the package. Each returned row is the registry entry plus `mechanism`, `tier` and `trigger`:

| `tier` | When |
|---|---|
| 必须交 (must deliver) | The mechanism is declared, and the concept is named in `required_concept_anchors` (or, when none is named, one of its `stage_terms` appears in `stage`). With no declared mechanisms, a changed path hitting the mechanism |
| 自动过 (covered by a probe) | Not a must, but the concept has a registered `probe` |
| 可待证 (may stay unproven) | Everything else that was considered |

`trigger` is "声明" (declared), the list of matching paths, "邻接" (adjacent) or "产物" (product). An undeclared mechanism name, or a named anchor that is not a current concept of a declared mechanism, raises `ValueError`.

Run from the repository root (for example paste into `python -B -`):

```python
from dtk import concepts

groups = [
    {"name": "loans", "paths": ["library/loan.py"], "products": ["counter"],
     "concepts": [
         {"anchor": "A", "criterion": "return dates", "condition": "return dates", "status": "active",
          "stage_terms": ["renewal"]},
         {"anchor": "B", "criterion": "hold dates", "condition": "hold dates", "status": "active",
          "probe": {"entry": "runner.py"}}]},
    {"name": "hours", "paths": ["library/hours.py"], "products": [],
     "concepts": [{"anchor": "C", "criterion": "opening hours", "condition": "opening hours", "status": "active"}]},
]
package = {"mechanisms": ["loans"], "stage": "renewal", "paths": ["library/hours.py"]}
for row in concepts.select(package, groups):
    print(row["anchor"], row["mechanism"], row["tier"], row["trigger"])
# A loans 必须交 声明
# B loans 自动过 声明
# C hours 可待证 ['library/hours.py']
```

**Attach.** `attach(attachment, rows, sources)` adds every selected anchor to the attachment's `required_reading` as must-read (marked `via: "机制确定性附入"`, "attached deterministically by mechanism"), removes it from `reference_titles`, adds it to `planned_anchors` and `script_ids`, stores the rows in `mechanism_concepts`, and adds an empty `concept_difference_template` (`{"differences": [], "readings": []}`) for the worker to fill in. `sources` maps an anchor to its receipt (`subject`, `question`, `answer`); without one, the concept's `condition` is used as the title.

**Review.** `review(rows, evidence, release=None, *, difference_file="concept-differences.json", ruling_exists=None, compare=None)` resolves each (mechanism, anchor, criterion) to one of four states. `evidence` is a list of `{path, sha256}`; a file whose digest no longer matches is not trusted.

| State | How it is reached |
|---|---|
| 已验证 (verified) | A reading file, linked either through the difference file's `readings` (`{anchor, sha256}`) or by having the file name of the concept's `probe.file`, has a matching digest, `passed: true`, a non-empty `release` (equal to `release` when you pass one), the same anchor and criterion, and `observations` with finite numbers **on both sides of the switch**: `enabled`/`disabled`, `on`/`off` or `开启`/`关闭`. Pass `compare` to use your own check instead |
| 已说明 (explained) | The difference file says `"state": "不适用"` (not applicable) **with a non-empty reason** |
| 已改动 (changed) | The difference file says `"state": "已改动"` and names a `new_receipt` that differs from the anchor and for which `ruling_exists` returns true; otherwise a warning is raised and the state stays unproven |
| 待证 (unproven) | The default: no qualifying evidence and no explanation |

"Not applicable" and "unproven" are deliberately different: the first is a reasoned statement someone signed off on, the second only means nothing was shown. The result has `states`, `counts`, `pending`, `required_missing` (must-deliver concepts that are not verified), `verified_readings` and `warnings`. A passing reading for a concept that already has a difference entry keeps the difference state and adds a warning.

The tests use the same loans/hours registry with concepts A, B and C, and run offline:

```powershell
python -B -m unittest discover -s tests -p test_concepts.py
```

**Limits.** You supply the registry, the receipts and the evidence files; the kit includes no probes that produce readings (see [known limitations](known-limitations.md)). A probe reading without numbers on both sides of the switch is never accepted as proof. Mechanism, tier and state names are in Chinese.

## 15. Progress view

`python -B -m dtk.progress` derives a status for each "task + stage" from dispatch orders, reports, acceptances, stops and open questions, without self-reported progress. See [Progress view](progress-view.md).
