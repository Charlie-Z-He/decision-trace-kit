# Known limitations and things not done

English | [简体中文](zh-CN/known-limitations.md)

## Not carried over; each project must provide its own

- **Dispatch channel, authorization and the stop controller**: in the original project a controlled channel controller handled authorization policy, the stop database, sending, and receiving reports. This repository keeps only the seams: stopping goes through `Gate.check(line)` (reads `stops.json` by default), sending is left to the project's own sender, and relevance intake can be embedded in the project's own report transaction (`dtk.review.capture` is a pure function).
- **Cross-machine transport**: the original project could deliver files through short-lived branches on a remote Git repository. Not carried over; any transport only needs to hand the original bytes to `intake.receive_record()`.
- **Deliverable probes and the L0–L4 grades**: for each obligation, the original project ran probes against a fixed version, checked "should fail" and "should pass" samples, and assigned a grade. The probes are tied to specific released artifacts (database release records, client screenshot entry points and so on) and cannot be made generic. The next section explains how to write your own.
- **JS/TS module edges**: the orphan check has built-in support for Python only. The original script parsed JS/TS with the local Node and the TypeScript compiler API; that was not carried over. If you need it, register a resolver in `orphans.MODULE_RESOLVERS`.
- **Classifying and grouping orphan entry points**: the original design suggested distinguishing formal entry points, test entry points, command-line and maintenance tools, and things reachable from documentation navigation, and grouping the display by directory and call chain. The original project had not implemented this at the time, and this repository does not have it either. For now you can only supply several entry points, and the results are not classified.
- **Documentation repository scripts for routes, task registration and framework registration**: these are tightly tied to the original project's task table format and framework registry, and were not carried over. Only the rules were written down, in the [documentation repository policy template](docs-repo-policy-template.md).
- **A lightweight entry for "discussion that has not yet become a ruling"** (at the end of each round, record "one sentence + topic + message location"): designed in section 6 of the original design document; not implemented in the original project.
- **Re-checking on change mid-task, and sending versioned add/remove differences**: `scope --since` can compare the additions and removals between two queries. Automatic re-matching after the task package changes mid-dispatch, and difference attachments, are not implemented.
- **Exact caching**: the design for caching and reusing match results keyed by task package digest, catalog, relations, model and instruction version is not implemented. The request bytes for a given order are fixed, so you can build your own cache on that.
- **Token counting**: the original project's tiktoken-based counting (an optional third-party dependency) was not carried over.
- **Identity verification in the handling ledger**: on claim, takeover and result submission, the original project checked the handling session's native log for a command carrying a random number (named-call witness). This repository keeps only a `witness` callback and does not verify by default; without it, `--actor` is only a self-reported identity. Per-order authorization of drafts and task packages, and notifications to the secretary's mailbox, likewise exist only as seams.
- **Formal-clause route: the lookup and dispatch path only**: looking up older, already-organized clauses through a tag vocabulary and reading them alongside the receipts is now included as an optional second route (see [concepts, section 13](concepts.md#13-the-formal-clause-route-optional-second-route)). Only the IDF-weighted lookup rule was carried over. The labelling-phase tools (merging labels, spot-check comparisons, working back from ideal tags) were not: you prepare `clauses.jsonl`, the vocabulary and the labels yourself.

## How to write your own deliverable probes

A probe answers "has this obligation been carried out in this fixed version?" The suggested shape (the original project's approach):

1. A probe refers only to the **logical source** registered for the deliverable (for example "the current head of the release repository", "the formal entry file"), and does not hard-code a version number.
2. Each probe first runs two control inputs, one that **should fail** and one that **should pass**. If a reading does not match expectations, record "invalid". If the target input is unreadable, or its digest or version does not match, record "unknown". Record green only when the controls pass and the target reading meets the bar.
3. Passing a necessary condition cannot on its own make a result green; keep "necessary condition" and "sufficient evidence" apart.
4. Each run result carries a provenance stamp (artifact digest, input digest, producer commit, whether the worktree was clean), which is recomputed and compared on review; hand-edited results should be detectable.
5. A result is valid only within that run's fixed scope and is not written back into the obligation definition.

## Behavior that differs from the original scripts

- The scope index cache is addressed by a digest of the scope directory's contents, and no longer requires the scope directory to be committed to Git (the original script addressed it by Git tree ID and refused uncommitted changes). The cost is losing the "only committed versions count" constraint; for real use, running it on a checkout after committing is recommended.
- The first-screen text is additionally truncated at `brief.max_chars` (the original script limited it by item count, and in practice it never exceeded 1,400 characters).
- A match result in the form `{"ids":[…]}` (the old single-tier format) is rejected outright; in v4 mode the original script raised an unhandled exception on such input.
- The heading of the "missing items" section of the statistics table no longer contains the original project's role name.
- Close-out backfill records only "was consulted"; "path verified on the same version" depends on probes and was not carried over.
- In the handling ledger, the generation returned by `claim`/`takeover` is the current value in the database plus one; the original script returned "the generation passed in by the caller plus one", so if the caller passed a wrong value, the generation in the return receipt did not match the database. The state in the database is the same in both. The original script's request table also recorded a controller sequence number; this repository removed that column.
- In handling ledger mode, when the matcher fails, `run_matcher` does not submit a result and only writes `matcher-error-N.json`; the host treats the order as incomplete once it is overdue. In the original project the secretary session dealt with this on its own, and there was no equivalent convenience entry point.
- The exemption check and the reminder about where major rulings belong were split out of the original gate script; major rulings are now determined from the to-be-split ledger (the original script scanned the 【主要】 (major) heading sections in formal documents and the receipt directory).

## Search, registry and checkout helpers

Usage is in the integration guide, sections [8](integration-guide.md#8-full-text-search) and
[9](integration-guide.md#9-registry-queries-and-review-hints-library-api).

**Full-text search**

- Markdown only. English is matched by whole words with no stemming, so "notice" does not find "notices".
  Everyday phrases from alias pages and the concept table work only when they contain non-ASCII text
  (they were made for Chinese), and need at least three characters.
- Without `fulltext.index` or `paths.cache`, every project uses the same file in the system temp directory.
  Set one of the two for each project.
- The index is a Python pickle file. Load only index files you built yourself.
- `serve` notices a change only through the Git commit of `root`, and only when `root` is the top folder of
  the repository. With a subfolder, a folder outside Git, or uncommitted edits, run `build` yourself and
  restart the service. Folders listed in `roots` that are not in Git are compared by file count, size and time.
- Word expansion needs a matcher that understands the `fulltext-expand-v1` request. The built-in fake matcher
  returns no words, and no real model was called in the tests.

**Registry queries and review hints**

- The declarations, the observed versions and the recorded calls all come from you. The functions do not
  choose an implementation and do not check whether your evidence is true.
- The built-in parser sees top-level Python functions and methods of top-level classes. Nested functions and
  calls through variables are not found.
- "Not observed" in `coverage` means only that your recording did not contain the call. It is no reason to
  delete the function.

**Checkout inventory**

- Read-only: it has no operation to remove a worktree or a branch, and `candidate` is not a permission to do so.
- It cannot tell whether a worktree is in use. Missing evidence, or evidence for another commit, keeps it
  under `review`; a check that fails does the same.
- If the list of worktrees or the target commit changes during the run, it raises `ValueError`; run it again.
- Ignored files count as local content unless your `regenerable` callback accepts them.

## Places in the source still changing or in dispute (not decided here; the fixed commit is authoritative)

- **Two sets of relations exist side by side**: fragment-level `relations.jsonl` (used by the scope index) and receipt-level `receipt_relation` (used by the attachment) each govern one layer, and the fixed commit did not unify them. Removing old items from the catalog looks only at fragment-level replace; attachment filtering looks at the receipt level. A receipt that has been replaced at the receipt level still appears in the catalog (the matcher can pick it, and the attachment then redirects to its successor).
- **Two sets of relation fields**: the older `relation` field in receipts (new/confirm/supplement/modify, relative to ruling list clauses) and the newer `receipt_relation` (relative to older receipts) exist side by side with different meanings.
- **Attributing the source of secretary must items**: in the statistics table, "secretary only / both" is counted using the must list after lineage processing (successors brought in through registered relations also count toward the secretary side). This is how the fixed commit implements it; whether it should count only the secretary's original submission was left undecided in the original project.
- **Default category**: rulings with no category are treated as "major", which makes the reminders about where major rulings belong more frequent than they should be.
- **Thresholds**: the first screen's 1,400 characters, 6 items, and a first-page over-fetch rate of no more than 20% are the original project's "first-round suggestions", not acceptance conclusions.
- **Split threshold**: the 80,000-character threshold for the full catalog is the value frozen in the second round of trials. How to split the catalog once it grows to about ten times its size, and whether recall holds after splitting, were never measured in the original project.
- **Deployment**: at the fixed commit, dispatch matching and relevance intake in the original project had only been rehearsed in isolated directories and had not yet been enabled on real service lines; there is no data on notification latency, crash recovery, or how real worker lines read the material.

## Tests and environment

- The tests use only the standard library and have been verified on Windows 11 with CPython 3.12; they have not been run on Linux/macOS (WSL on the local machine could not start because virtualization was not enabled). The code uses only `pathlib` and does not assume a drive letter, but this has not been tested. Python 3.10 and older fail with an error on import.
- Publishing fixed files depends on hard links within the same directory; FAT32/exFAT and some network shares do not support this.
- The tests and the drill create handoff directories in the system temp directory; if the temp directory happens to be inside a Git worktree, the handoff directory check refuses it (point `TMP`/`TEMP` outside the worktree).
- The tests for the orphan check and close-out backfill need `git` on the local machine.
- The full-text, registry and worktree tests need `git` as well.
- On Windows with a system code page other than UTF-8, set `PYTHONUTF8=1` before running the tests. Otherwise `test_cli_query_and_serve_rebuild_a_stale_index` fails, because it reads a subprocess's messages as UTF-8.
- The bytes of the example receipts take part in SHA-256 verification, and `.gitattributes` turns off newline conversion for them; if you copy the repository by other means and the newlines change, the digests in the example `sources.jsonl` will not match.
