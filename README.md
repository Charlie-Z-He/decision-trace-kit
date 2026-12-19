# decision-trace-kit

English | [简体中文](README.zh-CN.md)

decision-trace-kit is a stdlib-only Python toolkit for projects where a person makes decisions in
chat and AI agents carry out the work. It records every decision word for word and checks that none
are dropped. Before each task is handed out, it gives the worker only the few decisions that apply,
without pasting the whole history. You can check that it works with the 124 tests and a scripted
end-to-end drill on a fictional project; both run offline with no model and no API key
(`python -B -m unittest discover -s tests`, `python examples/library/drill.py`).

**Origin.** The kit was distilled from the coordination tooling of a private project in which
several AI agents worked together. The code was written by AI models, working to the author's
requirements, rule design and acceptance criteria. The numbers in the design notes come from that
project's own runs.

> **Language.** The README and everything under `docs/` are available in English and Chinese
> (use the switcher at the top of each page). The CLI messages and the code comments are currently
> in Chinese only.

## The problem

A long-running project builds up hundreds of rulings: "use X, not Y", "change that to Z", "we will
decide this later". Three things go wrong:

1. **Decisions get lost.** A ruling made in one conversation never reaches the person or agent who
   later builds the feature.
2. **Too much gets recorded to be useful.** Once there are hundreds of rulings, handing a worker
   all of them means the one that matters is buried, or a superseded one is followed by mistake.
3. **Tokens are wasted.** Pasting the whole decision log into every task is expensive, and it
   still doesn't guarantee the right ruling gets read.

The kit came out of a real project, and it addresses each problem separately:

| Goal | What the kit does |
|---|---|
| Don't lose decisions | Every ruling is filed the moment it is made and recorded verbatim (question and answer). Coverage is checked **per sentence fragment of the original wording**, not "some document mentions it somewhere". Uncovered fragments, overdue open questions and ledger mismatches are reported. An optional per-domain switch blocks new work until the gaps are fixed. |
| Find the one that matters | Before a task is dispatched, a **small model** reads a one-line-per-ruling catalog plus the task package. It returns two tiers of IDs: *must* and *maybe*. Scripts then drop invalid IDs and apply the **registered** supersede/narrow/supplement relations. They attach the exact wording and put only *must* items on a capped first screen (≤1,400 chars). |
| Don't waste tokens | Indexing, deduplication, validation and ranking run locally in Python. The model reads only the catalog and what is actually shown. After the task, the worker labels each must-read ruling *used / relevant but didn't change anything / not relevant*. Those labels go into **statistics only**, so you can measure over-fetching without letting a worker quietly weaken a rule. |

The matching step can be swapped out. The included drill uses a deterministic fake matcher, so it
runs with **no model and no network**.

## Optional parts

Three parts can be used on their own or added to the flow above. All three run without a model.

- **Formal-clause route.** Receipts cover rulings as they were made; older rulings that have been
  consolidated into clause documents never appear in the receipt catalog. Set `clauses.dir` and
  each dispatch order gets a second request in the same claim. The script picks the candidate
  clauses by tag lookup (a tag vocabulary plus adjacent concepts). The matcher chooses from that list
  under its own *must*/*maybe* caps, and both routes merge into one attachment and one first screen.
  Each route is retried on its own. If the clause route still fails, the order goes out marked
  "formal-clause matching pending"; if the receipt route fails, it is held as before. The drill shows
  all of this. Limits: recall depends on your tags, and the kit has no clause-labelling tools.
  See [concepts §13](docs/concepts.md#13-the-formal-clause-route-optional-second-route).
- **Mechanism concepts and evidence review** (`dtk.concepts`, library API). Picks, from your own
  registry of mechanisms, the acceptance criteria a task must deliver, attaches them as must-read,
  and at close-out resolves each criterion to verified, explained (not applicable, with a reason),
  changed, or still unproven. A probe reading counts only if its file digest matches and it has
  numbers on both sides of the switch. No CLI; you supply the registry and the evidence.
  See [concepts §14](docs/concepts.md#14-mechanism-concepts-and-evidence-review-library-api).
- **Progress view** (`python -B -m dtk.progress`). Derives one status per "task + stage" from
  dispatch orders, reports, acceptances, stops and open questions, never from self-reports, and lists
  inconsistencies between the records (A1–A9). It reads no database and no git; you pass the records in.
  See [docs/progress-view.md](docs/progress-view.md).

### Search and review helpers

These four do not take part in dispatch either. They read your files and report; none of them selects,
changes or deletes anything in your project. They need no model, except the optional `fulltext expand`.

- **Full-text search** (`python -m dtk fulltext`). Cuts every Markdown file of a documentation folder
  into sections and ranks them for a question, with the source path, the section heading and the matched
  words. Superseded rulings rank lower and name their successor. The index can be rebuilt incrementally
  or kept in memory by a local service. See
  [integration guide §8](docs/integration-guide.md#8-full-text-search).
- **Registry queries** (`dtk.assets`: `validate`, `find`, `impact`, `conflicts`). You declare which
  implementation is current for each job in your code, what it needs and what it provides. The functions
  check the declarations, look up the current implementation, list what a change reaches downstream, and
  compare the declared versions with the ones you actually observed.
  See [integration guide §9](docs/integration-guide.md#9-registry-queries-and-review-hints-library-api).
- **Review hints and evidence** (`dtk.assets`: `candidate_notes`, `structure_hint`, `corpus_export`,
  `coverage`). Notes on a change (an entry point gone or probably renamed, a stale registration, a file
  grown large, a numbered copy of an existing file), text quoted by line from a fixed commit, and a
  comparison of what is defined, what was seen running and what is registered. Hints only; they never block.
- **Checkout inventory** (`dtk.worktrees.inventory`). Lists the Git worktrees of a repository and says,
  for each one, why it still needs a look. There is no cleanup operation.
  See [known limitations](docs/known-limitations.md#search-registry-and-checkout-helpers).

## How it fits together

```
ruling ──submit──▶ handoff dir (outside any git worktree) ──receive──▶ receipts DB
   │                 (a "to be split" ledger row is written in the same transaction)
   │
   │          ledger check: coverage by fragment of the original wording
   │          → uncovered / overdue open questions / ledger mismatch
   │          (blocking is opt-in per domain; report-only by default)
   ▼
sync: mechanical catalog row per ruling       rulings a person has read → fragments, scope, relations
   │                                                                   │
   ▼                                                                   ▼
dispatch draft + task package ──dispatch start──▶ plain-text request (instructions + package + catalog)
                                       │   matcher (small model; the drill uses a fake one)
                                       ▼   returns only {"must": [ids], "maybe": [ids]}
       dispatch finish: drop invalid IDs → merge script hits → follow registered relations
                                       ▼
       attachment (verbatim wording, provenance, relation notes)
       + first screen "N must-read, K on this page" (≤1,400 chars)
                                       ▼
       dispatch seal ──▶ final dispatch order (attachment path + SHA-256 appended)
                                       ▼
       [optional handling ledger: named claim, takeover with generation counter,
        stale results rejected, sealed text verified before sending]
                                       ▼
       worker's final report labels every must-read item; missing items are listed
                                       ▼
       review receive (incomplete labels rejected; duplicates counted once) ──▶ review table
```

## Five-minute start

Requirements are listed in the next section. From the repository root:

```powershell
python examples/library/drill.py
```

The drill builds a fictional project, a small community library, in a fresh temporary directory
and walks the whole chain:

- It submits five rulings and one open question. A ruling that says "correction" but is declared
  as new is refused until confirmed.
- It checks coverage and finds that one three-part answer was registered with only two
  obligations, naming the missing sentence.
- It shows the blocking switch.
- It builds the catalog.
- It matches two dispatch orders. One shows a *narrow* and a *supplement* relation pulling in
  related rulings. The other shows a superseded ruling being filtered out and redirected to its
  successor.
- It receives two worker reports. A report with a missing label is rejected first, and a
  resubmitted report is counted once.
- It writes the statistics table and scores against example answers.
- It runs the handling ledger: claim, takeover (generation 1 → 2), a stale result rejected, a send
  refused before sealing, the sealed order verified, and the attachment read back.
- It runs the formal-clause route: clauses appear on the first screen next to receipts, both
  routes' results are submitted together in the handling ledger, a clause route that fails twice
  still lets the order go out with a "pending" flag, and a package with no usable tag is refused
  before any file is written.
- It shows the stop gate.

The console shows file names only. To choose where the files go, pass a new directory outside any Git
worktree: `python examples/library/drill.py --out <new-dir>`.

Run the tests:

```powershell
python -B -m unittest discover -s tests
```

Derive a progress view from the fictional library's records (writes `progress.md` and
`progress.json`):

```powershell
python -B -m dtk.progress --records examples/library/progress/records.json --out <output-dir>
```

On a console that isn't UTF-8 (for example Git Bash on Chinese Windows, or a minimal Linux locale),
Chinese output may look garbled. Set `PYTHONUTF8=1` or run `python -X utf8 …`.
Set `PYTHONUTF8=1` for the tests as well in that case: one full-text test reads a subprocess's
messages as UTF-8 and fails under another code page.

### Search a documentation folder

Full-text search works on its own, without rulings or a handoff directory. Put two small files in a new
folder:

```markdown
<!-- corpus/guide/lending.md -->
# Lending guide

## Loan periods
Books go out for 21 days. Picture books go out for 14 days. See [reminders](reminders.md).
```

```markdown
<!-- corpus/guide/reminders.md -->
# Reminders

## Overdue notices
Overdue notices are sent by email only, one week after the due date.
```

and a config next to `corpus/`, saved as `fulltext.json`:

```json
{
  "schema": "dtk-config-v1",
  "domains": ["lending"],
  "fulltext": { "root": "corpus", "index": "cache/fulltext.pkl" }
}
```

Then, with the repository root on `PYTHONPATH`:

```powershell
python -B -m dtk --config fulltext.json fulltext build
python -B -m dtk --config fulltext.json fulltext query "overdue notices by email"
python -B -m dtk --config fulltext.json fulltext build --incremental   # after editing the files
```

The query prints `1. guide/reminders.md ｜文档 ｜小节「Overdue notices」`: the path, its authority class
(文档, "document", is the default) and the best section. Add `--json` for scores and matched words.

### Using it in your own project

1. Copy `examples/library/dtk.json` and edit the domains, deliverables, task-ID pattern and
   task → deliverable map. `docs/integration-guide.md` explains every field.
2. Create `obligations/` and `obligations/scope/` next to the config.
3. Choose a handoff directory **outside any git worktree**: set `paths.handoff` or the
   `DTK_HANDOFF_DIR` environment variable.
4. File rulings and check coverage:

```powershell
python -m dtk --config dtk.json submit --type ruling --line desk --domain lending --subject "…" --witness "…" --session "…" --question "…" --answer "…" --receipt-relation new
python -m dtk --config dtk.json ledger check
```

5. To use a real model as the matcher, use `--matcher command:"<your command with {request} {result}>"`
   or write a `dtk.matcher.Matcher` subclass. `examples/matchers/anthropic_messages.py` is an
   untested example that uses the official `anthropic` SDK.

`python -m dtk --help` lists all commands: submit, receive, resolve, pending, witness-check, ledger,
gate, relations, sync, scope, score, match, dispatch, clauses, review, orphans, search, fulltext and brief.
The progress view has its own entry point, `python -m dtk.progress`.

## Requirements

- **Python 3.11 or newer.** The package refuses to import on older versions. Tested on CPython 3.12
  on Windows 11.
- **SQLite with FTS5**, through the standard `sqlite3` module. Official CPython builds for Windows
  and macOS include it, and so do most Linux distributions.
- **No third-party packages** are needed to run the toolkit, the tests or the drill. Optional extras:
  - `markdown-it-py`: makes the orphan checker's Markdown link parsing exactly CommonMark. A stdlib
    fallback is used when it is absent.
  - `anthropic`: only for `examples/matchers/anthropic_messages.py`.
- **git** on `PATH` for the orphan-check and close-out tests.
  The full-text, registry and worktree tests use it too.
- **Hard links.** Fixed files are published with `os.link` inside the same directory, which gives
  atomic create-if-absent. File systems without hard links (FAT32/exFAT, some network shares) are
  not supported for the handoff, dispatch or output directories.
- **Handoff and output directories must not be inside a git worktree** (a deliberate guard). Tests
  and the drill use the system temp directory. If your `TMP`/`TEMP` happens to be inside a
  worktree, point it elsewhere.
- **Unicode file names.** The drill writes files with Chinese names (for example the statistics
  table), so the file system must accept them. Paths may contain non-ASCII characters and spaces.
  Nothing assumes a drive letter or Windows-style paths, but **the suite has not yet been run on
  Linux or macOS**.
- **Line endings.** Example ruling files are hashed byte for byte. `.gitattributes` turns off
  newline conversion for them. If you copy the repository by other means and newlines change, the
  example hashes will not match.

## What is not included

The original project had a controlled dispatch channel: authorization policy, stop database, sender
and per-session identity witness. It also had cross-machine transport over git and deliverable
probes that grade each obligation against a released build. These are tied to that deployment and
are **not** included. The kit leaves small seams for them instead: a stop gate (`check(line)`), a
notify hook, a witness hook, and `receive_record()` for any transport. `docs/known-limitations.md` lists
everything that was left out and the places where the source itself was still unsettled.

## Documentation

| Document | Contents |
|---|---|
| [docs/concepts.md](docs/concepts.md) | Concepts: receipts and fragments, obligations and exemptions, coverage, minor and open items, supersede relations, scope, two-tier matching, attachment and first screen, after-the-fact relevance, held-out blind tests, orphan check, blocking switch |
| [docs/progress-view.md](docs/progress-view.md) | Progress view: record format, how each status is derived, the A1–A9 checks, rule table |
| [docs/integration-guide.md](docs/integration-guide.md) | Integration guide: every config field, directory layout, every command, wiring into your own dispatch flow, plugging in a real model |
| [docs/design-notes.md](docs/design-notes.md) | Design trade-offs and measured lessons from the original project, including approaches that failed |
| [docs/known-limitations.md](docs/known-limitations.md) | Known limitations and open disagreements in the source |
| [docs/provenance.md](docs/provenance.md) | Provenance: which part of the original project each module came from, and what was changed or omitted |
| [docs/docs-repo-policy-template.md](docs/docs-repo-policy-template.md) | A template for the companion documentation-repository rules (two status axes, single source of truth, size limits, "file the ruling before acceptance", …) |

## Repository layout

```
dtk/                 the toolkit (CLI: python -m dtk)
  intake.py          receipts, return receipts, queue, witness gate, pre-cutover receipts
  ledger.py          "to be split" ledger, fragment coverage, open-item deadlines, blocking switch
  relations.py       receipt-level relations (replace / narrow / supplement)
  scope.py terms.py  lookup of reviewed fragments by deliverable, path, topic (the script path)
  catalog.py         mechanical catalog, matcher request, two-tier result validation, attachment
  clauses.py         formal-clause data: catalog, vocabulary, labels, grades, tag lookup, corrections
  clause_route.py    formal-clause route: request, result validation, merge into the attachment
  concepts.py        mechanism concepts: deterministic selection, attachment, evidence review
  progress.py        progress view (python -m dtk.progress); rules in progress_rules.json
  matcher.py         pluggable matchers: FakeMatcher (deterministic), CommandMatcher (external)
  dispatch.py        pre-dispatch matching flow (start/claim/tick/finish/seal), stop gate
  handling.py        optional handling ledger: claim, takeover generations, seal registry
  review.py          after-the-fact relevance intake, attachment read-back, statistics table
  score.py           scoring against fixed answers (strict / overlap, one-to-one)
  orphans.py         orphan modules and documents at a fixed commit
  search.py          ruling-list search
  fulltext.py        full-text section search: build, query, local service, optional word expansion
  assets.py          registry queries, review hints, quotes from a fixed commit (library API)
  worktrees.py       read-only inventory of Git worktrees (library API)
  brief.py           capped start-of-task brief
  sync.py            mechanical catalog rows from received rulings
  prompts/dispatch-v4.txt  matcher instructions
  prompts/clause-reading-v2.txt  formal-clause reading instructions
examples/library/    fictional example project and the drill
examples/matchers/   example matchers using Claude Haiku 5.5: anthropic_messages.py (the only file needing a
                     third-party package) and claude_cli.py (through the Claude Code command line)
tests/               unit and end-to-end tests (stdlib only)
docs/                documentation (English); docs/zh-CN/ holds the Chinese originals
```

## Provenance

Extracted and generalized from the coordination tooling of a private multi-agent project (see
**Origin** above). The code follows the released version of that tooling. The documentation-repository rules come from that project's
governance documents. The kit contains none of that project's rulings, conversations, hosts or
product content, and all example data was written from scratch. See `docs/provenance.md`.

## License

Released under the [MIT License](LICENSE). Copyright (c) 2026 Charlie Z He.
