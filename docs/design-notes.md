# Design trade-offs and measured lessons

English | [简体中文](zh-CN/design-notes.md)

This document records why the system in the original project ended up the way it is, including the approaches that did not work. The numbers come from the original project's design drafts, rerun records and scoring records (2026-11-28 to 11-29); any number whose source could not be verified has been left out. Terms such as "must-see receipt" and "held-out package" are explained in [Concepts](concepts.md).

## 1. Preventing loss: filing cannot depend on someone remembering

**Starting point**: at first the original project had only three obligation files and four pilot obligations. A ruling counted as covered as soon as one obligation cited its anchor anywhere. The remaining major rulings only went into an "unclassified report", and minor rulings and open questions had no filing rule at all. The review concluded: "the few that are registered won't be lost; the ones that aren't registered get lost just the same."

**Changes (five)**: the intake script generates the to-be-split row in the same step and reconciles both ways; minor and open items are also filed, and open items carry a trigger condition or a review date; coverage is computed per fragment of the original wording; an orphan module check; the blocking switch was built first and is off by default.

**Measured**: a read-only rerun on the real receipt directory found a backlog of **258** rulings and questions (the earlier estimate was about 93), with **893** fragments of original wording uncovered, all of them missing to-be-split rows. "Coverage per fragment" was what first measured the real size of the backlog. Lesson: without reconciliation, you cannot even estimate how much has been lost.

**Trade-offs**:

- Blocking is based only on hard facts (uncovered, overdue open items, ledger-source mismatch). Soft quality metrics must never cause a hard failure. This was an existing rule in the original project: blocking on soft metrics makes people route around the gate.
- The switch is turned on per domain and is off by default. The report includes a preview of "what would be blocked if it were turned on now". A domain's switch is turned on only after its backlog is cleared and the user approves.
- The machine coverage check can point out a missing anchor, but **cannot tell when both sides missed the same layer of meaning**. For rulings on authorization, cross-domain hard constraints and ambiguous replacements, the original project had two people split them independently and then compared; all other rulings were split by one person with spot checks.

## 2. Finding the one that really matters: lexical matching alone is not enough

**Scope index, first version** (one or two topic keys set by hand): 35 receipts, 47 fragments. On the tuning package it found 45/45 must-see fragments, but **on the held-out package under strict scoring only 11/23**. There were two causes: the topic keys were set too narrowly, and for unorganized receipts it gave only a total count (196 unreviewed) and no candidates.

**Second version** (added a lexical index, listed the top 3 unreviewed leads, removed the hand-set topics): the implementer reported that the lexical index alone retrieved 24/45 on the tuning package. The question author then wrote 4 new held-out packages and scored them: **the new held-out packages scored 0/6, 0/3, 0/4 and 0/5 by fragment, and 0/16 by receipt**; the original held-out package scored 15/20 by receipt. The new held-out questions were phrased differently (the questions used words that mean the same as the receipts' words but are written differently), so there was no lexical match at all. A further 3 appeared only among the unreviewed leads, and 18 did not appear at all; only 4 of the 24 unreviewed leads were hits.

**Root cause**: of 261 receipts, only 35 had been organized by a person; the unorganized ones could only be reached lexically. And "organize in batches according to the scope of upcoming work" itself depends on retrieval first finding the relevant unorganized receipts: a chicken-and-egg problem.

**Conclusion**: the user ruled out running embedding or retrieval models on the local machine. Matching was instead given to the standing "secretary" session: the semantic work of "understanding and picking" goes to a small model, whose input is a one-line-per-receipt mechanical catalog plus the task package, so receipts do not have to be organized one by one first. The script path was kept, and the two paths are combined as a union.

## 3. Small-model selection: the bottleneck is the prefilter, not the model

| Trial | Conditions | Held-out must-see receipts (secretary alone / union) | Notes |
|---|---|---|---|
| First (8 held-out packages) | Read the whole 261-line catalog at once | 29/36 / 32/36 (script alone 15/36) | On the new held-out packages: secretary 14/16, script 0/16; 16/50 outside the answer key, most re-judged as relevant; 8 packages batched together took about 117k tokens |
| Round 1 (16 packages) | **Catalog split into books by domain, 3 books per package in the first pass** | Original held-out 8/20 / 15/20; new held-out 9/16 / 9/16 | Of the 38 receipts the secretary did not pick, **34 were never given to it by the prefilter**, and 4 were given but not chosen |
| Round 2 | Back to the whole catalog, single file | 8 held-out packages, by valid ID: 31/36 (same questions in round 1: 17/36) | Picked more: 115 in total, 72 outside the answer key; 9 packages rejected for exceeding the hard cap of 12 |
| Round 3 | Whole catalog, two tiers (must/maybe) | must tier 25/32, both tiers 28/32, union 29/32 (7 packages scored) | must tier 51 receipts, 21 outside the answer key |
| Round 3 rescored with a must cap of 12 | Same batch of raw results | Held-out must 30/36, both tiers 33/36, union 34/36 | must 71 receipts in total, 33 outside the answer key; tuning packages union 37/37 |

Lessons:

1. **Prefiltering by splitting the catalog into books by domain keeps out what should have been given**. At the current size (261 lines, about 61k characters for the whole catalog) the **whole catalog should be given at once**. Split into books only after the catalog grows past a threshold, and then the model must be allowed to request other books based on meaning, and the books it did not read must be recorded.
2. **Small models like to over-select**. With the count hint removed, each package got about 14 receipts, more than 60% of them outside the answer key; a hard cap that rejects the result then loses the whole package. This was changed to two tiers: uncertain items go into maybe, and **only must goes on the first screen**. The cap applies only to must, and anything over it is truncated, not rejected.
3. **Bad IDs are only dropped: not filled in, and not a reason to reject the whole package**. In round 3, one package was rejected because one ID in its must list had a timestamp copied wrong by 1 second; with the bad ID removed, that package's must was 4/4. Now an ID whose only error is the timestamp, and whose hash segment matches exactly one receipt, is marked "suspected copying error" and dropped.
4. **Single-file requests** cut tool calls per package from 7–9 to 4–6, but going from 3 books to the full catalog raised tokens per package from about 95k to about 123k. The room for saving tokens is in caching (reusable when the task package summary, catalog version, relations version, model and instruction version are the same) and in splitting into books once the size grows, not in "giving less of the catalog".
5. Another model group was compared at one point: under concurrency it hit provider rate limits, had a low delivery rate and took a long time per package. The user finally ruled to use only Haiku 5.5.

## 4. Relations cannot be left to the small model's on-the-spot judgment

In the first trial the secretary **wrongly judged 2 must-see rulings as "already replaced"**, while correctly identifying 1 replacement. After round 3 was wired into the dispatch flow, another problem was found: only 3 relations had been registered at the time, and an old ruling that had already been corrected was sent out unchanged as "must read" with no marking at all. One of the causes was that every submission had filled in the relation as new.

Changes:

- The receipt intake **forces every new ruling to declare explicitly** its relation to older receipts; one that contains correction wording but declares new must be confirmed.
- The attachment acts only on registered relations: replace redirects to the successor, narrow marks the scope, supplement lists both together. Where a correction hint exists but nothing is registered, it is only marked "may have been corrected, to be checked".
- Two items were added to scoring: how many must-read items are registered as replaced, and how many have only unregistered hints.
- The existing backlog is backfilled by someone familiar with the original rulings (the original project backfilled 20: replace 1, narrow 7, supplement 12).

## 5. Scores on tuning questions do not show generalization

The second version of the scope index looked acceptable on the tuning packages, yet scored 0/16 on the new held-out packages (section 2). The original project's approach: someone familiar with the original rulings first writes an answer key for each task package at a fixed commit; the first batch has at least 12 task packages, at least 4 of them held out, and the implementer cannot see them while tuning the ranking; after that, every real missed receipt adds a new question, and the question author also keeps independent new questions, "to avoid improving only on the old questions". Scoring reads only the answer file passed in explicitly and never looks for one on its own.

The labeling itself can also miss things: one of the question author's held-out packages left out a relevant receipt, the implementer retrieved it, and on re-judging it was found relevant. Hits outside the answer key must go back to the question author for re-judging; they cannot all be counted as over-fetch.

## 6. Worker lines' relevance judgments go into statistics only

To see how many of the "must read" items were actually used, the user asked for a statistics table: at close-out, the worker gives each must-read item one of three values, and the script checks that the set is complete before filing and summarizing it. By design this **goes into statistics only**: a single subjective "not relevant" does not change a ruling's force, its relations, retrieval weights or the must-read scope. Otherwise a worker could quietly weaken constraints through its reports. Missing receipts are sorted by how often they were mentioned and, after a reviewer confirms them, turned into held-out questions.

## 7. Orphan check: if it does not close, the only answer is "unknown"

The first version, on real deliverables, put everything into unknown as soon as any one point was unresolved: 0 orphans, 1,008 unknown. After rework (registering the basis for each added edge one by one), unknown fell to 62, unresolved edges fell from 305 to 6, and there were 943 orphan candidates. But the candidates were noisy: each deliverable had only one formal entry point registered, so test scripts and standalone command-line tools were all listed as candidates (19 of the documentation repository's 27 check scripts, including the receipt script that was in use; 631 of the client's 916 candidates). Lesson: **entry points must be registered by category** (formal entry points, test entry points, command-line and maintenance tools, documentation navigation), otherwise the list is unusable; a shorter list cannot be the pass condition. This repository supports multiple entry points, but categorizing entry points and showing them grouped is still not implemented (see [Known limitations](known-limitations.md)).

## 8. Token accounting

- Scripts do indexing, deduplication, validation and ranking, and spend no model tokens; worker lines read only the first screen and the original text they choose to expand.
- The first-screen budget keeps the original project's existing **1,400-character** total cap, with at most 6 related rulings; for the first batch, the suggested over-fetch rate on the first page is no more than 20% (this is a suggested threshold, to be adjusted from measurements; missed authorizations and hard constraints are reported separately and do not loosen with the budget).
- The cost of the secretary reading the catalog is counted separately: in the original project's round 3, each of the 16 subtasks took 88k–138k tokens, about 1.916M tokens in total (whole catalog, two tiers). This was a trial batch, not a per-package price; before going live, record tokens separately for the secretary's input, output, follow-up lookups, cache hits and the worker line's brief, and report the median and the high values.

## 9. Other trade-offs

- **Receipts live outside the worktree**: original receipts and the receipt store are kept in an external handoff directory, so handling files do not get mixed into the code or documentation repository; receipts are immutable, and a receipt with the same number but different text is rejected.
- **Hard-link publishing**: fixed files are published atomically with "same-volume hard link = create only if the target does not exist"; replaying the same content is harmless, and different content is refused rather than overwritten. `os.link` fails across drive letters; one of the original project's tests once failed because `git clone --local` could not create hard links across drives. Here the code and tests only create links within the same directory tree.
- **Matcher failure is not the same as zero selections**: missing files, rejections and timeouts are each listed separately; if a single rerun still fails, a "matching pending" attachment is produced, and by default dispatch is not allowed through.
- **"Read" is never declared by the system**: generating, delivering and receiving do not count as read, and the system never produces "all must-read items done".
