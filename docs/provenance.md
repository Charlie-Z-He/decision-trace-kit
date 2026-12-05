# Provenance

English | [简体中文](zh-CN/provenance.md)

## Sources

| Source | Version | Used for |
|---|---|---|
| Released version of the original project's documentation repository (with the loss-prevention system merged in) | Released version of 2026-11-29 | **Current source**: the code follows this version's behavior; the documentation repository rules have also been checked against this version (maintenance rules, collaboration conventions, shared general rules) |
| Candidate branch of the original project's loss-prevention system | Candidate version of 2026-11-29 | Source for the first round; it is an ancestor of the released version, and the differences between the two are covered under "Second-round sync" below |
| The original project's design and acceptance material | Design drafts, re-runs and scoring records from 2026-11-28 to 11-29 | Design rationale and measured numbers |

The original project is a private project carried forward by several AI agents working together; what was extracted here is its coordination infrastructure. To keep this repository fully separate from the original project, it does not publish the original repository's address or commit IDs. This repository contains none of the original project's ruling texts, session IDs, thread IDs, host names, local paths, tokens, blind-test questions and answers, or product design content; all example data was written from scratch.

## Files carried over

| This repository | Source (`checks/`) | Changes |
|---|---|---|
| `dtk/intake.py` | `intake.py` | Domains, deadlines and the handoff directory now come from configuration; removed remote Git transport (`intake_git.py`) and the cross-check against formal document references; the witness gate is now a separate function |
| `dtk/ledger.py` | `obligation_intake.py`, plus the exemption check and ownership reminder from `obligation_gate.py` | Category markers, open-item wording and fragment boundaries now come from configuration; obligations are now read from `obligations.jsonl`; removed the probe dependency and the inference of task card directories |
| `dtk/relations.py` | `receipt_relations.py` | Hint wording now comes from configuration; the frozen receipt directory now comes from configuration |
| `dtk/terms.py` | `scope_terms.py` | Logic unchanged |
| `dtk/scope.py` | `scope_lookup.py` | Deliverable → domain mapping taken from configuration; cache is now addressed by content digest; removed project-specific inference and probe-level backfill from the start-of-task hook |
| `dtk/score.py` | `scope_score.py`, `secretary_tiers.metrics` | Logic unchanged |
| `dtk/catalog.py` | `secretary_trial.py`, `secretary_tiers.py`, `receipt_selection.py` | Kept only the v4 dispatch scheme; model name, instructions, caps, rows per catalog volume and page length now come from configuration; added `parse_request` |
| `dtk/dispatch.py` | `dispatch_match.py` | The controller dependency was replaced by the stop gate `Gate`; added `init_root` and `run_matcher` |
| `dtk/review.py` | `reading_review.py`, `match_attachment_read.py` | Added a standalone `receive()` (originally called inside the controller's receipt transaction); `read_back()` comes from `match_attachment_read.py`, and instead of a policy file the evidence directory is now passed in directly |
| `dtk/handling.py` | `match_channel.py` | Handling table structure and state rules copied as is; controller policy, the secretary's mailbox and the named-call witness were replaced by the `gate`/`notify`/`witness` seams; removed the controller sequence number column; see below |
| `dtk/orphans.py` | `obligation_orphans.py`, `source_graph.py` (Python part), `obligation_links.py` | Removed Node/TypeScript; `markdown-it-py` is now optional with a standard-library fallback; entry points are now given by a list |
| `dtk/search.py` | `ruling_search.py` | Paths of the list and the concept table now come from configuration |
| `dtk/brief.py` | `compact()` from `startup_brief.py` and the brief part of `scope_lookup` | No longer identifies the worktree by Git remote and branch; fixed hint lines now come from configuration |
| `dtk/sync.py` | None (new glue) | The original project used a one-off script to extract the catalog mechanically from a fixed copy |
| `dtk/matcher.py` | None (new) | In the original project the secretary session started a background sub-agent; here it is abstracted into a pluggable interface |
| `dtk/prompts/dispatch-v4.txt` | `work/obligations/scope/secretary/haiku-dispatch-v4.txt` | Only the version name in the title line was changed (model name removed) |
| `examples/library/drill.py` | Rewritten to match the coverage of `dispatch_match_drill.py` | No longer depends on the controller, the file queue stub or fake worker line logs |
| `tests/` | Modeled on `obligation_intake_test`, `intake_test`, `receipt_relations_test`, `scope_lookup_test`, `secretary_trial_test`, `reading_review_test`, `ruling_search_test` | All fixtures written from scratch; the original tests depended on real scope data in the original repository and could not be moved over directly |

## What was left out, and why

| Source | Reason |
|---|---|
| `channel_*.py` (the controlled channel controller and its policy, SQLite database, wake-up, replay and so on) | Tied to the original project's local deployment; as required, only the interface is described in the documentation (see section 5 of the [integration guide](integration-guide.md)) |
| `intake_git.py` | Tied to the original project's remote receipt repository and keys; transport is a seam instead |
| `obligation_probes.py`, `obligation_replay.py`, `obligation_diff.py`, the provenance stamp in `evidence_verify.py`, `obligation_system_test.py` | The probes target the original project's specific released artifacts and document samples and are hard to make generic; how to write probes is described in [known limitations](known-limitations.md) |
| `obligation_split_compare.py` | Script that compares two people's independent splits; depends on the original project's split draft format; the practice was written into the policy |
| v1, paired-v1/v2, third-round v3 and the recomputation entry points in `secretary_trial.py`; old instructions and trial records under `secretary/` | Trial history; only the final v4 scheme was kept, and the trial conclusions were written into the [design notes](design-notes.md) |
| `scope_replay.py` | Tied to the original project's twelve-package comparison and tiktoken counting; scoring is provided by `score` and `match score` |
| `workflow.py`, `close_audit.py`, `route_lineage.py`, `framework_registry.py`, `task_lineage.py`, `project_overview.py` and other documentation repository scripts | Deeply tied to the original project's task table, route registration and framework registry formats; the generic parts (receipts, brief, search) were carried over, and the rules were written into the [documentation repository policy template](docs-repo-policy-template.md) |
| `import_edges.cjs` | JS/TS parsing; needs the local Node and TypeScript |

## Second-round sync (candidate version → released version)

Between the two versions there were 8 commits in total, with changes to 20 files under `checks/`. Each was handled as follows.

**Synced**

| Source change | This repository | Test or drill |
|---|---|---|
| `receipt_relations.legacy_receipt_hashes`, and the receiving side of `intake.py` switched to it: receipts written to disk before relation declarations became mandatory are read back by fixed ID and digest of the original bytes, without adding a declaration; a registration conflict or invalid digest is an error | `intake.legacy_receipts/legacy_receipt_hashes`, optional file `pre-cutover-receipts.jsonl` in the scope directory | `test_handling.PreCutoverTest` |
| `secretary_trial.Catalog` and `scope_lookup.build` add pre-cutover receipts to the catalog and the to-be-reviewed backlog; `receipt_relations main` counts them as existing receipts when checking lineage | `catalog.Catalog`, `scope.build` (also included in the index cache key), `relations.check_file`; `sync` does not add them twice | Same as above |
| A receipt carrying `reviewed_new` no longer triggers the "may have been corrected" hint | `relations.Relations` | `test_reviewed_new_suppresses_hint` |
| `reading_review.read_attachment` split out: an unreadable attachment reports a clear error; if the attachment carries a `dispatch_id`, it must match this order | `review.read_attachment`; `capture` now calls it | `test_read_back` |
| `match_attachment_read.py`: the worker line re-reads the attachment and writes a read-back receipt; replaying the same content is harmless | `review.read_back`, `dispatch read-back` | `test_read_back`, drill 4b, `test_cli_managed_dispatch` |
| `match_channel.py`: request registration (one ID binds only one set of bytes), claim by the primary handler, takeover by a fallback handler with a stated reason, generations, stale results not adopted, adopted results cannot be changed, stop constrains claiming but not result submission, seal registration, verification before sending | `handling.Handling` | `test_handling.HandlingTest` (6 cases), drill 4b, `test_cli_managed_dispatch` |
| Managed mode of `dispatch_match.py`: register the request after `start`; `finish` requires an adopted result from the current generation; the attachment records `dispatch_id`; `seal` first requires an existing attachment, then registers the seal | `dispatch.Match(handling=…)`; "no attachment yet, not released" applies in both modes (as in the source) | Same as above, plus `test_seal_before_send` |
| Mandatory relation declaration at the receipt entry point, and `--confirm-new` | Already carried over in the first round (the candidate version had it); this round wrote the handling of "pre-cutover receipts" into section 7 of the [documentation repository policy template](docs-repo-policy-template.md) | Existing `test_declarations_at_intake` |

**Left out**

| Source change | Reason |
|---|---|
| `match_channel.check_draft` (per-order authorization of drafts and task packages), and the evidence root and old liaison session checks in `config` | Depends on the controller's authorization policy format; authorization belongs to the project's own dispatch channel |
| The named-call witness in `match_channel` (random number, command template, log check) | Verifies identity from the local session's native log and is tied to the original project's deployment; a `witness` callback is left instead |
| `match_channel.observe` dropping a pointer into the secretary's mailbox | Depends on the controller's mailbox; a `notify` callback is left instead |
| Changes to `channel_*.py` (desktop session ID aliases, batch closing of wake-up audits, and so on) | Controlled channel and local bridging; by agreement, not moved |
| `workflow.py` and `startup_brief.py` loading scope search per command, with other commands working normally when the module is missing | Neither was carried over (see "What was left out" above); in this repository scope search is inside the package, and `brief` already skips search when the scope directory has no `sources.jsonl`, so the "missing module" case does not arise |
| `scope_lookup.register` moved to `workflow.py` | Same as above; this is about how the original project organized its command line |
| Changes to `close_audit_test.py`, and two newly added explanatory documents (key points for the secretary taking an order; a request to release attachments after actual reading) | The former belongs to the close-out audit, which was not carried over; the latter are operating instructions for the original project's local deployment, contain session identifiers, and were not moved; the generic order of steps for taking an order was written into section 5 of the [integration guide](integration-guide.md) |
| Changes to `receipt_relations_test.test_cutover_snapshot_and_replay` and `secretary_trial_test` | Depend on the original project's real catalog (fixed version number, 270 receipts, real receipt IDs); the behavior is covered by newly written fixtures |
| Real data registered by the original project in `pre-cutover-receipts.jsonl` and `receipt-relations.jsonl` | Real receipts; not moved |

**Added in a later update**: the retrieval route using "a tag vocabulary for older clauses, table lookup, and reading together", which was still changing when this table was written, has since been generalized into `dtk/clauses.py` and `dtk/clause_route.py`; the docstring at the top of each module lists what was changed. `dtk/concepts.py` and `dtk/progress.py` (with `dtk/progress_rules.json`) were added in the same update; see [concepts, section 14](concepts.md#14-mechanism-concepts-and-evidence-review-library-api) and [Progress view](progress-view.md).

## Dependencies

At run time only the Python standard library is used. Optional: `markdown-it-py` (CommonMark parsing for the orphan check; a standard-library fallback is used when it is absent); `anthropic` (only for `examples/matchers/anthropic_messages.py`).
