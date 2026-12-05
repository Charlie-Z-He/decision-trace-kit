# Progress view

English | [简体中文](zh-CN/progress-view.md)

## What it solves

"Where is each task?" is usually answered from what a worker says about itself, or from a progress table someone fills in by hand. Both drift away from what actually happened. The progress view answers the same question **only from records that already exist**: dispatch orders, reports, report handling, acceptances, stop orders and open questions. For every "task + stage" it gives one status, the records the status is based on, and a list of inconsistencies between the records.

It is a pure function (`dtk/progress.py`): it reads no database, runs no git command, calls no model and does not go online. You convert your own project's records into the generic record format below and pass them in. The same input always produces the same bytes.

## Minimal example

From the repository root, with the fictional community-library records that ship with the kit:

```powershell
python -B -m dtk.progress --records examples/library/progress/records.json --out <output-dir>
```

This writes `progress.md` and `progress.json` to `<output-dir>`. Without `--out`, the Markdown table goes to standard output. Use `--rules <file>` to swap in your own rule table. On Windows consoles that are not UTF-8, set `PYTHONUTF8=1` first.

An abridged excerpt of the resulting table, with the column headings and the basis and inconsistency columns paraphrased in English (in the real output, status names, headings and check texts are in Chinese, as in the rest of the CLI output):

| Task | Stage | Status | Main status | Blocked by | Based on | Inconsistencies |
|---|---|---|---|---|---|---|
| E01 | 筹备 | 停工 | 已派未回 | 停工 | dispatch order `control:jobs:job-e01-1`; stop `control:controls:events-desk` | — |
| H01 | 初稿 | 已回待验 | 已回待验 | — | dispatch order, report `control:reports:rep-h01-1` | — |
| S01 | 调研 | 等你决定 | 已派未回 | 等你决定 | baseline `progress-baseline.json#S01`; open question `questions.jsonl#q-s01-noise` | A7 baseline not confirmed by the user |
| W01 | 实现 | 验收通过 | 验收通过 | — | second dispatch order, its report, acceptance `reviews.json#W01-2` | — |
| W02 | 实现 | 退回返工 | 退回返工 | — | dispatch order, report, acceptance `reviews.json#W02-1` | A5 obligation `loan.reminder` not carried out |

The example data has 8 rows. The behaviors it does not show (A9, acceptance limits, acceptance bound to a named report) are covered by the unit tests, which run offline:

```powershell
python -B -m unittest discover -s tests -p test_progress.py
```

## Input: generic records

One JSON object. `ref` is a pointer back to the original record (for example `file#line` or `db:table:key`); when it is missing, one is generated from the record type and ID.

| Key | Shape |
|---|---|
| `tasks` | `[{task, stage?, stages?, line?, ref?}]` — the task registry: current stage and stage order. If the key is absent (`null`), the "not in the registry" check is skipped; an empty list means every task counts as unregistered |
| `dispatches` | `[{id, task, stage?, line?, time?, obligations?, ref?}]` |
| `reports` | `[{id, dispatch?, task?, stage?, commit?, time?, obligations?, ref?}]` — when `dispatch` is given and found, the task and stage are taken from the dispatch order |
| `processing` | `[{report, outcome, time?, ref?}]` — an `outcome` listed in the rule table's `returned_outcomes` counts as sent back |
| `acceptances` | `[{task, stage?, commit, verdict, report?, time?, round?, limits?, ref?}]` — `verdict` must be one of the rule table's `verdicts.pass`/`verdicts.fail` values |
| `obligations` | `[{id, dispatch, fulfilled, ref?}]` — optional; when present it takes precedence over working out fulfilment from reports |
| `open_questions` | `[{id, task, stage?, time?, answered, ref?}]` — no `stage` means the question hangs on the whole task |
| `stops` | `[{scope, words?, time?, released, ref?}]` — `scope` is a line name, `"*"` means every line |
| `baseline` | `[{task, stage?, line?, status, refs?, surveyed_at?, confirmed, ref?, …}]` — the starting state for tasks that predate the records; other fields are copied to the output unchanged |
| `commits` | `{commit: true/false}` — whether each commit exists, as probed by the caller; a missing entry means "not probed" and does not raise A1 |
| `link_issues` | `[{task, stage?, detail, ref?}]` — records the caller could not link up (for example an acceptance naming a report ID that does not exist) and therefore did not pass in |
| `as_of` | ISO time; used only for the A6 overdue hint |

## Output

`progress.json` has the schema `dtk-progress-view-v1`: `{schema, rules, as_of, rows}`. Each row has `task`, `stage` (`—` when there is none), `line`, `status`, `main_status`, `source` (`records` or `baseline`), `blocked`, `basis` (`[{kind, ref}]`), `findings` (`[{id, level, text, detail, refs}]`) and `baseline`. `progress.md` is the same content as a table. Neither file contains percentages, self-reported progress or estimated completion dates.

## How a status is derived

**Rounds.** The latest dispatch order for a "task + stage" opens the current round; with no dispatch order, the latest report without one does. The status looks only at the current round. Older rounds show up only in the inconsistency checks.

**Main status**, first match wins (the order lives in `dtk/progress_rules.json`):

1. 验收通过 (accepted) — the latest report in this round has a passing acceptance bound to it;
2. 退回返工 (sent back) — that report was failed at acceptance, or its handling outcome is in `returned_outcomes`;
3. 已回待验 (reported, awaiting acceptance);
4. 已派未回 (dispatched, no report yet);
5. the `baseline` status, when there are no dispatch orders or reports for this row;
6. 未派工 (not dispatched).

**Overlays.** 等你决定 (waiting for your decision) when an unanswered open question hangs on the task or stage, regardless of the main status. 停工 (stopped) when the line, or every line, has an unreleased stop order, but only for 未派工, 已派未回, 退回返工 and 不确定 (uncertain); a stop does not hide work that is already reported or accepted. When an overlay applies, `status` shows it and `main_status` keeps the underlying state.

**Which acceptance counts.** An acceptance that names a `report` is bound only to that report: both the report ID and the commit must match. It is **not** applied to other reports that happen to carry the same commit. An acceptance without `report` is bound by commit to the latest report in the round; if there are several, the latest one counts. An acceptance with `limits` sets the status from its verdict as usual, and the limit text is added to the basis as 验收限定 (acceptance limits). An acceptance that names an earlier report of the same row appears in the basis only and does not change the status.

**Inconsistency checks** (`findings`):

| ID | Level | Meaning |
|---|---|---|
| A1 | error | A report's commit does not exist in the repository (per the caller's `commits` map) |
| A2 | error | The acceptance is bound to a commit that is not the latest report's commit (an older version was accepted) |
| A3 | error | An acceptance exists but there is no report at all |
| A4 | error | A report exists but its dispatch order cannot be found |
| A5 | error | An obligation carried by the dispatch order was not carried out in the report |
| A6 | hint | Still no report after the hint period; off by default (`hours` is `null` in the rule table) and needs `as_of` |
| A7 | hint | The baseline status has not been confirmed by the user |
| A8 | error | The registered current stage is earlier than the records show, or a record refers to a task or stage the registry does not have |
| A9 | error | The caller passed a `link_issues` entry for this row; that record was not counted in the status |

## Rules are data

Statuses, overlays and checks are listed in `dtk/progress_rules.json` (schema `dtk-progress-rules-v1`). You can rename statuses, reorder them, change `returned_outcomes` or the verdict words, or set the A6 `hours`, without touching code. The `when` fields can only name predicates that exist in `dtk/progress.py`; an unknown name is rejected when the table is loaded.

## Limits

- Only as good as the records you pass in. It does not look in git or any database: whether a commit exists, and whether an acceptance really refers to the report it names, are checked by the caller (`commits`, `link_issues`).
- A9 does not find broken links by itself; it only places the caller's findings on the right row.
- Status names, check texts and the Markdown headings are in Chinese.
- It reports state; it does not decide what to do next, and it does not authorize dispatch or acceptance.
