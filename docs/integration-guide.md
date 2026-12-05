# Integration guide

English | [简体中文](zh-CN/integration-guide.md)

## 1. What you need

- Python 3.11 or newer (the standard-library `sqlite3` must include FTS5; official CPython builds do).
- Git (the orphan check and the close-out back-fill read fixed commits).
- A handoff directory **outside any Git worktree**, holding the original receipts and the receipts database (`receipts.sqlite3`). By default the scripts refuse a handoff directory inside a worktree, so that handling files cannot end up in a code or documentation repository.
- A project config `dtk.json`, plus the obligations directory and the scope directory (you can copy and adapt them from `examples/library/`).

The toolkit needs no installation: run `python -m dtk` from the repository root, or copy `dtk/` into your project and add it to `PYTHONPATH`.

## 2. Config fields

The config is JSON. Relative paths are resolved against the directory that contains the config file. Any field you leave out takes its default from `dtk/config.py`.

| Key | Meaning | Default |
|---|---|---|
| `schema` | Always `dtk-config-v1` | Required |
| `project` | Project name, for display only | |
| `domains` | List of domain keys. A receipt's `domains` may only use these values. Lowercase ASCII letters, digits, underscores or hyphens only (they are used as catalog book names) | Required |
| `deliverables` | Deliverable → list of related domains; the first one is the primary domain. The scope index filters fragments by deliverable, and to-be-reviewed counts are counted per its domains | `{}` |
| `task_deliverables` | Task ID → default deliverable, used as a fallback by the start-of-task brief when there is no task package | `{}` |
| `default_deliverable` | Deliverable used as the next fallback | The first deliverable |
| `task_pattern` | Regular expression for task IDs | `[A-Za-z][A-Za-z0-9-]*` |
| `paths.handoff` | Handoff directory. The environment variable `DTK_HANDOFF_DIR` or the command-line option `--handoff-dir` takes precedence | None |
| `paths.obligations` | Obligations directory | `obligations` |
| `paths.scope` | Scope and catalog | `obligations/scope` |
| `paths.claims` | Ruling list JSONL (optional): used for `rule_ids` validation and by `search` | None |
| `paths.search_concepts` | Query concept table for `search` (optional) | None |
| `paths.cache` | Cache directory for the scope index | `dtk-scope/` in the system temp directory |
| `intake.forbid_handoff_in_worktree` | The handoff directory must not be inside a Git worktree | `true` |
| `intake.max_bytes` | Size limit per receipt | 1 MiB |
| `intake.due_minutes` | Deadline for first handling, in minutes: `{"urgent":15,"normal":120}` | Same as shown |
| `intake.open_default_review_hours` | Default review interval for an open receipt that has no review point | 24 |
| `ledger.major_marker` / `minor_marker` / `open_marker` | Category markers in titles | 【主要】【次要】【未决】 (major / minor / open) |
| `ledger.open_phrase` | Regular expression; a whole sentence that matches is recorded as open | 以后再说、暂缓、之后再定、等…再定 ("we'll talk about it later", "on hold", "decide later", "wait for … then decide") |
| `ledger.fragment_boundary` | Regular expression for automatic fragment boundaries | Chinese and English sentence punctuation and line breaks |
| `relations.hint` | Words that suggest a ruling may have lineage; if one appears while the relation is declared new, `--confirm-new` is required | 更正、纠正、取代、替代、改为、改成、修正、不再、补充 ("correction", "correct", "supersede", "replace", "change to", "change into", "amend", "no longer", "supplement") |
| `relations.previous` | Sentence patterns of the "correcting the previous one" kind | |
| `matching.prompt` | Matcher instruction file | `dtk/prompts/dispatch-v4.txt` |
| `matching.prompt_version` | Instruction version name; goes into the attachment metadata and the statistics table | `dispatch-v4` |
| `matching.model` | Model name, only recorded in metadata; which model is actually called is up to the matcher | `unspecified` |
| `matching.limits` | Limits for the two tiers | `{"must":12,"maybe":12}` |
| `matching.full_catalog_chars` | If the catalog's total size is at or below this many characters, the whole catalog is given in one go | 80,000 |
| `matching.book_rows` | Rows per book when the catalog is split into books above the threshold | 32 |
| `matching.page` | Items per page on the first screen and in the attachment | 6 |
| `matching.timeout_seconds` | Default wait limit for `dispatch tick` | 300 |
| `matching.answer_clip`, etc. | Truncation lengths for answers and questions in catalog rows; a short answer (fewer than 16 characters) is shown with its question at up to 200 characters | 70 / 70 / 200 |
| `handling.secretary` | Primary handler in the handling ledger (the only handler who can make the first claim on a matching request); if empty, dispatch uses the simple mode with file-based claiming | `null` |
| `handling.fallbacks` | List of fallback handlers (each can take over by stating a reason); must not include the primary handler | `[]` |
| `handling.db` | Handling database file name, relative to the dispatch root | `handling.sqlite3` |
| `clauses.dir` | Folder of formal-clause data (see [Formal-clause data](#formal-clause-data)). Setting it turns on the formal-clause route; empty means dispatch uses the recent-ruling route only | `null` |
| `clauses.prompt` / `prompt_version` / `prompt_sha256` | Clause reading instruction file, its version name, and an optional digest that must match before a request is written | `dtk/prompts/clause-reading-v2.txt` / `clause-reading-v2` / not checked |
| `clauses.model` | Model name for this route, recorded in metadata only | `unspecified` |
| `clauses.top` | How many top-ranked clauses go into the list (standing clauses are added on top) | 150 |
| `clauses.limits` | Caps for this route's two tiers, separate from `matching.limits` | `{"must":12,"maybe":12}` |
| `clauses.label` | Name of the route used in hints and error messages | 正式条款 ("formal clauses") |
| `clauses.manifest_schema` / `manifest_limits` | Schema name of the per-request manifest; whether the caps are written into it (when off, validation uses 12/12) | `clause-request-v1` / `true` |
| `brief.max_chars` | Total character limit for the first screen and the start-of-task brief | 1,400 |
| `brief.blocks` | Fixed hint lines that always appear in the start-of-task brief (defined by the project) | `[]` |

## 3. Directory layout

```
<project>/dtk.json
<project>/obligations/
    obligations.jsonl          obligations: {"id","ruling":["r-xxxxxxxx"],"text"}
    non-obligations.jsonl      exemptions: {"ruling","category","reason","successor"?}
    fragment-claims.jsonl      fragment claims: {"receipt","source_sha256","fragment","kind","ref"|"reason"}
    fragment-breaks.jsonl      extra fragment boundaries: {"receipt","source_sha256","offsets":[…]}
    question-events.jsonl      trigger events: {"id","at","evidence"}
    intake-policy.json         {"enforce_domains":[]}
    inventory.jsonl            orphan-check entry points: {"deliverable","root","modules":{"entries","directories"},"documents":{…}}
    module-dispositions.jsonl  orphan dispositions: {"deliverable","commit","path","status","reason"}
    edge-resolutions.jsonl     added edges: {"deliverable","commit","columns","entries","file","hole","targets","blobs","reason"}
<project>/obligations/scope/
    sources.jsonl              receipts a person has read and split into fragments
    pending.jsonl              receipts not yet reviewed (generated by sync, do not edit by hand)
    pre-cutover-receipts.jsonl optional: pre-cutover receipts filed before relation declarations were enforced, same fields as pending (see below)
    fragments.jsonl            fragments: {"id","anchor","quote","summary","topics","kinds","state"}
    relations.jsonl            fragment-level relations: {"old","new","mode","topics"}
    receipt-relations.jsonl    receipt-level lineage back-fill: {"old","new","kind","basis","scope"?}
    concepts.json              {"terms":{topic:[synonyms]},"parents":{topic:[broader]},"paths":{path-prefix:[topics]},"path_aliases":{},"exclusions":[]}
<handoff directory (outside the worktree)>/
    requests/<request-id>.json receipts (original records)
    receipts.sqlite3           receipts database (return receipts, to-be-split ledger)
```

**Pre-cutover receipts**: receipts that the project accepted before it started enforcing "a new ruling must declare its relation to older receipts", and that are not yet in the catalog, can be registered in `pre-cutover-receipts.jsonl` by "receipt ID + SHA-256 of the original bytes". When the receiving side replays these original bytes, it no longer demands the missing declaration (the receipt keeps only its to-be-reviewed status; it is given no relations and no ruling force). A receipt with the same ID but changed bytes does not get this treatment. An ID that duplicates one in `sources.jsonl`/`pending.jsonl`, or a digest in the wrong format, makes the whole file an error. Like `pending.jsonl`, these receipts go into the catalog and the to-be-reviewed backlog, and `sync` does not add them a second time. If a receipt contains words like "更正" ("correction") but a person has checked that it really is a new matter, add `"reviewed_new": true` to its catalog row and it will no longer be flagged with "可能已被更正" ("may have been corrected").

In `fragments.jsonl`, `quote` must occur **exactly once** in the answer of the corresponding receipt. Only `state` C (confirmed by the user) or B (execution baseline) counts as current; P/Q/S serve only as hints.

### Formal-clause data

Only needed when `clauses.dir` is set (see [concepts, section 13](concepts.md#13-the-formal-clause-route-optional-second-route)). The example project has a complete set in `examples/library/clauses/`.

```
<clauses.dir>/
    clauses.jsonl      clauses: {"anchor":"<path>#<id>","domain","title","scope","state","points":[{"state","text"}],"successors":[]}
                       a clause with state S is not listed; its ID is redirected through successors
    redirects.jsonl    optional: {"old","to":[anchors],"kind","note"}, for example merged duplicate anchors
    vocabulary.json    {"version","tags":[{"id","class","name","includes","excludes","synonyms","related"?,"paths"?}]}
                       id prefix d. deliverable (must match a configured deliverable), m. module or folder (paths are globs), c. concept
    labels.jsonl       {"anchor","tags","basis","insufficient"?,"text_sha"?}; basis must appear verbatim in the clause
    supplement.jsonl   optional: {"anchor","tags","basis","source","by","date"}; only adds tags
    grades.jsonl       optional: {"anchor","grade":"主要|次要","basis","by"} (major / minor); unlisted clauses are 未分级 (ungraded)
    questions.jsonl    optional: {"anchor","source","question","quotes"?}, the question the clause answered and the verbatim answer
    relations.jsonl    optional receipt → clause corrections: {"old":clause anchor,"new":receipt ID,"kind":"replace|narrow|supplement","scope","basis","by","date"}
```

`python -m dtk --config dtk.json clauses check` validates all of these and prints a summary (clauses, redirects, vocabulary size, synonym clashes, graded count, clauses without usable tags by domain, relations). It exits with code 1 when a relation is invalid, including one that names a receipt that is not in the catalog yet. `clauses preview --package package.json` shows, without any model, which tags the package resolved to and which clauses the lookup would put in must, maybe and standing.

## 4. Commands

Every command has the form `python -m dtk --config dtk.json <command>` (or set the environment variable `DTK_CONFIG`). On error the exit code is 1 and the error message goes to standard error.

### Intake

| Command | Purpose |
|---|---|
| `submit --type ruling --line L --domain D --subject … --witness … --session … --question … --answer … --receipt-relation new` | Build a receipt from fields and file it. For a narrow, add `--receipt-relation narrow --related-receipt <old-id> --relation-scope "…"`; if it contains correction words but really is a new matter, add `--confirm-new`; for an open item, add `--ruling-kind open --review-at …` or `--trigger …`; to resolve an open item, add `--resolves <id>` |
| `submit --request file.json` | Import a receipt that is already written (the bytes are stored as they are) |
| `receive --all-local` / `receive --id <id>` | The maintaining side receives receipts and books them (validates, records the return receipt, writes the missing to-be-split row) |
| `pending [--domain D] [--line L] [--all] [--json]` | Receipts waiting to be merged, returned, urgent or overdue |
| `resolve --id <id> --status answered --result "…"` | Record how a receipt was handled; `published` requires `--doc-ref --doc-path`; a final status cannot be changed afterwards |
| `witness-check --witnessed yes --request-id <id>` | Witness gate at close-out: if you say you witnessed the user's answer, the corresponding ruling must already have been filed |

### Reconciliation and gate

| Command | Purpose |
|---|---|
| `ledger check [--as-of time] [--out file]` | Read-only reconciliation; outputs ledger, coverage, issues, preview |
| `ledger rebuild` | Only fills in missing rows; conflicting and extra rows are left in place and reported |
| `gate [--domain D …]` | Gate report (mode, soft reminders, reconciliation); with `--domain`, actually checks according to the switch, and exits with code 1 if blocked |
| `relations --check backfill.jsonl [--emit merged-list]` | Validate a receipt lineage back-fill (together with existing registrations and the declarations in the receipts) |

### Scope, catalog and matching

| Command | Purpose |
|---|---|
| `sync` | Mechanically add received rulings to `pending.jsonl` |
| `scope --deliverable X --path P --topic T [--page N] [--json]` | Look up current fragments by work object; `--fragment ID` shows the verbatim original wording; `--history` shows superseded ones; `--pending` lists those awaiting review; `--since previous.json` shows only additions and removals |
| `scope --observe <receipt-id> --task T --repo R --base SHA --head SHA` | Close-out back-fill: record the paths in this diff as "previously consulted" for that receipt, so later path lookups can offer it as a lead |
| `score --inputs packages.jsonl --answers answers.jsonl --out scores.json` | Score the scope-index path |
| `match prepare/replay/score --trial new-dir --packages packages.jsonl [--answers …]` | Offline batch matching trial: prepare writes the requests; after the matcher writes its results, replay produces the attachments; score locates misses stage by stage |
| `clauses check` | Validate the formal-clause data and the receipt → clause corrections (see [Formal-clause data](#formal-clause-data)) |
| `clauses preview --package package.json` | Show the package's tags and the clause lookup result, without a model |

### Dispatch

| Command | Purpose |
|---|---|
| `dispatch init --root R` | Create a dispatch root (including the marker file) |
| `dispatch start --root R --order O` | Call after the draft is final: generates the request and publishes the claim signal; safe to call repeatedly |
| `dispatch claim --root R --order O --attempt N` | Claim by the matcher host; `launch=false` means it is already claimed or already finished, so do not start it again |
| `dispatch finish --root R --order O --attempt N` | Call after the host has confirmed that the matcher process has ended; if the first attempt did not complete, a second attempt is created automatically |
| `dispatch tick --root R --order O --attempt N [--timeout seconds]` | Follow-up check on a directory event or lost contact: if there is a result it finishes; if the deadline has passed it finishes as timed out; otherwise it returns "waiting" |
| `dispatch run-matcher --root R --order O [--matcher fake\|command:…]` | Convenience entry point: claim → call matcher → finish |
| `dispatch seal --root R --order O` | Produce the final dispatch order `jobs/O/dispatch.json`; refuses while matching is pending or there is no attachment yet |
| `dispatch read-back --root R --dispatch jobs/O/dispatch.json --evidence-root R --out readback.json` | The worker line re-reads the attachment: checks that the path is inside a registered directory, the digest matches, it belongs to this order and matching is complete, then writes a read-back receipt (this only proves the attachment is readable; it does not count as "read") |

When `handling.secretary` is set, dispatch runs in **handling ledger mode** (the commands below are available only in this mode, and the behavior of `claim`/`finish` changes accordingly):

| Command | Purpose |
|---|---|
| `dispatch status --root R [--order O]` | List unclaimed requests, or the status of each attempt of one order |
| `dispatch claim --root R --order O [--actor primary-handler]` | Claim by the primary handler; returns the generation; refused if someone already holds it or it is already done |
| `dispatch takeover --root R --order O --actor fallback-handler --reason "…"` | A fallback handler takes over by stating a reason; the generation goes up by one and the earlier claim is recorded as "撤销" (revoked) |
| `dispatch submit --root R --order O --actor A --generation G --result result.json` | Submit the result for this generation; if the actor is not the current holder or the generation does not match, it is recorded as "迟到结果" (stale result) and not adopted; once adopted, the attachment is generated immediately |
| `dispatch submit … [--result result.json] --clause-result clauses.json` | With the formal-clause route on: submit both routes' results for this generation in the same submission (at least one of `--result` and `--clause-result` is required) |
| `dispatch finish --root R --order O` | Replay the attachment projection from the result already adopted in the handling database (for crash recovery) |
| `dispatch verify --root R --order O [--dispatch …] [--evidence-root …]` | Pre-send check: the body must match the seal registration, and the attachment must be readable, belong to this order and have matching complete |

`jobs/O/draft.json` looks like `{"sequence":1,"envelope":{"id":O,"task":T,"line":L,"instruction":"…"}}`; `jobs/O/package.json` looks like `{"id":O,"task":T,"deliverable":X,"domain"?:D,"paths":[…],"topics":[…],"goal":"…"}`. Any other fields in `envelope` are kept as they are.

With the formal-clause route on, `package.json` may also carry `"tags":[…]` (vocabulary IDs), and the job folder gains `run-N/clauses/` (the clause request, manifest and result), `clauses-N.json` (the clause route's verdict for attempt N), `adopted-N/` (in handling ledger mode, the raw bytes of the adopted results, the only place `finish` reads them from) and, when needed, `ungraded-clauses.json`.

### Reports and statistics

| Command | Purpose |
|---|---|
| `review receive --db stats-db --dispatch jobs/O/dispatch.json --report report.json --evidence-root R` | Validate and book the relevance labels in a final report |
| `review table --db stats-db --out table.md` | Read-only summary into the statistics table |

A report looks like `{"id":"…","dispatch_id":O,"final":true,"relevance":{"must":[["receipt-id","用上了"],…],"missing":[],"maybe_used":[]}}`. "用上了" means "used"; the other labels are "相关但没改变做法" (relevant but didn't change the approach) and "不相关" (not relevant).

### Other

| Command | Purpose |
|---|---|
| `orphans --deliverable X --commit <full SHA> [--stdlib-markdown]` | List of orphan modules and documents |
| `search "query" [--domain D] [--include-history]` | Search the ruling list (supersede chains jump automatically to the current clause) |
| `brief --task T [--line L] [--package package.json]` | Capped start-of-task brief; by default it first runs the blocking switch for the deliverable's domains; `--no-gate` skips this |

The progress view has its own entry point and does not read `dtk.json`: `python -m dtk.progress --records records.json [--rules rules.json] [--out dir]`. See [Progress view](progress-view.md).

## 5. Wiring into your own dispatch flow

The recommended seam: **after the dispatch draft is final and before your existing send checks**.

1. The dispatching side writes `draft.json` and `package.json` and calls `dispatch start`.
2. The matcher host (in the original project, the resident "secretary" session) receives the signal file `signals/O-1.json` and calls `claim`; it starts the matcher only if `launch=true`. The matcher writes to the `result` path.
3. After confirming the process has ended, the host calls `finish`; on lost contact or when the deadline passes, `tick` is the fallback. If the first attempt did not complete, one more run happens automatically, and the two requests are byte-identical.
4. `seal` produces the final dispatch order; hand it to your own sender. **If your sender checks an authorization digest of the body, it must register the final body with the attachment reference appended.** The original draft's digest cannot approve the body after content has been appended.
5. Before starting, the worker reads the attachment at the path given in the body and checks its SHA-256. At close-out it fills in `relevance` in its final report, and your receiving side calls `review receive` (this can sit inside your own report transaction; `dtk.review.capture` is a pure function).

**Stop gate**: `Match(cfg, root, order, gate=…)` accepts any object with a `check(line)` method; to stop, it just raises an exception. The default `FileStopGate` reads `stops.json` under the dispatch root (`{"stopped":["*"]}` stops everything, or list specific lines). `start`, `claim` and `seal` all check for a stop first: while stopped, there are no new claims, no reruns and no sealing; results already in flight can still be accepted. The original project wired this step into the control end of its own controlled channel; this repository does not include that part.

**Handling ledger mode** (`dtk.handling.Handling`, passed as `Match(..., handling=h)`): suited to deployments where matching is handled by a resident session or by several people in rotation. A request is registered at `start`, and one (order ID, attempt number) pair can be bound to only one set of request bytes. Only the primary handler can make the first claim; a fallback handler can take over by stating a reason; each claim or takeover increases the generation by one. A result must come from the current holder with a matching generation, otherwise it is recorded as "迟到结果" (stale result) and not adopted; a result already adopted can only be resubmitted unchanged. Claims and takeovers are subject to stops; submitting a result is not (an in-flight result can be stored, but nothing can be sealed while stopped). `seal` registers the order in the handling database (order ID → digest of the final body, digest of the attachment), and that registration cannot be changed for the same order. **Your sender must call `Handling.verify_dispatch(envelope, evidence_roots)` before sending.** It rejects a body that was modified, an attachment outside the registered directories, an attachment that belongs to another order, and an order whose matching is pending ("匹配待办", matching pending).

`Handling` leaves two callbacks. `notify(order, attempt, digest)` is called once when a new request is waiting to be claimed and its line is not stopped (the original project used it to drop a pointer into the secretary's inbox). `witness(actor, action, key)` is called before every claim, takeover and result submission; raising an exception refuses the action. The original project used it to find, in the handling session's own native log, the command carrying a random nonce (a "named-call witness"), to prevent claims under someone else's name. That was tied to the local session log format and was not carried over; by default nothing is checked. Without a `witness` hook, `--actor` is only a self-reported identity. **Do not treat it as authentication.**

**Mechanism concepts** (`dtk.concepts`, optional): if your project keeps a registry of mechanisms and their acceptance criteria, call `select()` on the task package, `attach()` the rows to the attachment dictionary while your own flow builds it, and run `review()` on the worker's difference file and probe readings at close-out. `dispatch` does not call these functions, so where they hook in is up to you; note that `finish` publishes the attachment under its digest, so changes made after that are not part of the sealed attachment. See [concepts, section 14](concepts.md#14-mechanism-concepts-and-evidence-review-library-api).

**Authorization**: "匹配完成" (matching complete) only means the reading material is ready. It grants no right to dispatch. Who may dispatch, whether something may be sent, and when to stop are still decided by your own flow.

## 6. Plugging in a real small model

The matcher interface has a single contract: read a plain-text request and write one JSON object `{"must":[…],"maybe":[…]}` to the "result path" given in the request. There are two ways to plug one in:

- **Command line**: `--matcher "command:<command template>"`; `{request}` and `{result}` in the template are replaced with absolute paths. A command that exits non-zero or does not write the result file is treated as "not completed" and run once more. Example:

  ```powershell
  pip install anthropic
  python -m dtk --config dtk.json dispatch run-matcher --root R --order O --matcher "command:python examples/matchers/anthropic_messages.py {request} {result}"
  ```

  `examples/matchers/anthropic_messages.py` uses the official Anthropic Python SDK to call `claude-haiku-5-5` (the background small model the original project finally chose was Haiku 5.5). The SDK reads credentials from the environment. On a refusal, a truncated reply, or a reply that is not JSON, it does not write the result file.
- **Python**: subclass `dtk.matcher.Matcher` and implement `match(request_text) -> dict`, or override `run(request_path, result_path)`, then call `Match.run_matcher(n, matcher)`.

Some practices the original project verified:

- **Give everything at once**: the request is a single plain-text file containing the instructions, the task package and the whole catalog, so the model does not have to re-read in parts or open items one by one (after the original project switched from several files to one, tool calls per package dropped from 7–9 to 4–6).
- **Don't let the model judge supersession**: the instructions say plainly "do not decide on the spot which item has been superseded" (不要临场判定哪条已被取代); supersession is left to the registrations.
- **Two tiers, only must goes on the first screen**: small models tend to over-select; put uncertain items in maybe, and show only must on the first screen.
- Record the model and the instruction version in `matching.model` and `matching.prompt_version`. The statistics table groups by version, so after changing the model or the instructions you can compare the share of "不相关" (not relevant).
- After changing the model, the instructions or the catalog structure, rerun the held-out questions (`match score`) before deciding whether to switch it on.

## 7. Getting started on an existing project

1. First turn the historical rulings into receipts one by one (`submit --request`), book them with `receive --all-local`, and build the mechanical catalog with `sync`. You do not need to split each one by hand first: the catalog alone lets the matcher see every receipt.
2. Use `ledger check` to see the backlog: uncovered fragments, overdue open items, major rulings with no owner. Work through it in batches by the task packages about to start; in each batch, read only the relevant receipts and fill in fragments, scope, relations and obligations in one pass.
3. Write known corrections, narrows and supplements into `receipt-relations.jsonl` and validate them with `relations --check`.
4. Write a batch of task packages and reference answers, and keep part of them private with the question setter as held-out questions.
5. Only after a domain's backlog is cleared and it passes the held-out questions should you consider turning on blocking for that domain.
