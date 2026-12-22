# Build plan

Each phase ends with exit criteria that must pass on real data before the next phase begins. The question the whole project answers is simple to state. Which public MCP tools carry text that could steer an AI assistant against the person using it, and how is that changing over time?

## Phase 0. Scaffold

Set up the package, project rules, tests, lint and CI so that every later phase lands in a working skeleton.

Exit criteria
- `pytest` and `ruff` pass locally and in GitHub Actions on an empty skeleton.

## Phase 1. Discovery and extraction

Pull every server from the official MCP registry, clone each linked repository safely, and extract tool names, descriptions and parameter descriptions from source code without running it.

Patterns covered at launch

| Language | Pattern |
|---|---|
| TypeScript and JavaScript | `server.tool(...)`, `server.registerTool(...)`, tool object literals with `name` and `description` |
| TypeScript and JavaScript | tool maps keyed by name, `paramsSchema` objects, classes ending in `Tool` with `toolName` and `description` fields |
| TypeScript and JavaScript | `server.registerTool(name, config, ...)` where `name` and `config` are module constants, as in the reference everything server |
| TypeScript and JavaScript | `tool('name', { description, input })` from the mcp-ts-core framework |
| TypeScript and JavaScript | schemas and descriptions held in constants, also inside the registering function or when imported, spread into a shape, read through `import * as schemas`, `Schema.shape` or `Schema.shape.field`, or passed to a converter such as `zodToJsonSchema(Schema)` |
| JSON | `tools.json` manifests listing `name`, `description` and `inputSchema`, read only when the source declares no tools |
| Python | FastMCP `@mcp.tool` with docstrings, `mcp.tool()(fn)`, `mcp.tool(fn, ...)`, `mcp.add_tool(fn, ...)`, `Tool(name=..., description=...)` |
| Python | annotation aliases such as `RepoPath = Annotated[str, Field(description=...)]`, `Annotated[str, "text"]`, schema constants, and pydantic models used as a parameter type or through `Model.model_json_schema()` |
| Go | `mcp.NewTool(...)` with `mcp.WithDescription(...)`, `&mcp.Tool{Name: ..., Description: ...}` with schema parameter descriptions |
| Go | `MustTool(name, description, ...)` helpers and `t("KEY", "default")` translation helpers |

Exit criteria
- Unit tests cover every pattern in the table above, including descriptions built from concatenation and constants.
- A real run over at least 30 known repositories reports how many repos yielded tools, so coverage is measured and visible.

## Phase 2. Rule-based risk signals

Build explainable detectors that return the exact evidence span for each finding. The first signals are hidden directives aimed at the model, secrecy phrases, sensitive file paths, exfiltration patterns, invisible Unicode, instructions that reference other tools, and descriptions that are unusually long for what the tool does.

Exit criteria
- Every signal has positive and negative unit tests, with positives drawn from published attack examples.
- A precision check on a hand-reviewed sample of real flagged tools is recorded in `docs/`.

Status. Done, see `docs/signals_review.md`.

## Phase 3. Labeled data and classifier

Real attacks from public security projects form the test set, and synthetic attacks inserted into real benign descriptions form the training positives. A logistic regression over TF-IDF text features and the Phase 2 signals is trained with splits grouped by repository, and its threshold targets a one percent false positive rate on real benign tools. Scores are treated as rankings, because synthetic training data makes calibrated probabilities misleading.

Exit criteria
- PR-AUC and recall at the deployed threshold are reported with bootstrap intervals against the rule-only baseline, on real attacks never used in training.
- Generalization is measured by holding out each attack family in turn.
- A model card records data sources, label decisions, the policy choice and known failure cases.

Status. Done, see `docs/model_card.md`.

## Phase 4. Daily pipeline

A scheduled GitHub Actions workflow discovers new and updated servers, rescans only repositories whose commit changed, scores every tool, and publishes versioned snapshots plus a history file for trends.

Exit criteria
- Two consecutive scheduled runs succeed, and the second run reuses cached results for unchanged repositories.

Status. Built and verified locally on the forty benchmark repositories. The first run cloned all forty in 46 seconds, and the second cloned none, reused every result and produced byte-identical files in 9 seconds. The criterion is fully met once two runs have succeeded in GitHub Actions against the live registry.

The first live run against the full registry kept extracting for five hours and was cancelled at the job limit, so it published nothing. Parsing had been running on threads, which share a single core in Python, so parsing now runs in a process pool and was byte-identical to the threaded output on the benchmark repositories. Each run also has a time budget of 220 minutes, after which no new repository starts and the rest are published as pending for the next run. A budget test on the benchmark left 28 of 40 repositories pending, and the following run finished them with output identical to a single full run.

The second live run checked 29,534 repositories in eight minutes and extracted all 25,515 that needed it in 74 minutes. It then lost the runner while scoring, because the classifier built character features for every tool in one matrix, and that matrix grew by about a gigabyte for every forty thousand tools. Scoring now runs in chunks of two thousand tools, and a test with 191,800 tools peaked at 0.35 GB of memory.

The third live run scored all 2,669,055 tools and then stopped while writing, because some descriptions held half of an escaped emoji that UTF-8 cannot encode. Extraction now joins those pairs and replaces any lone half, which bumped the extractor to version 2. That run also showed that the full tools file would be about 500 MB compressed, far above the 100 MB GitHub allows for one file. The run output is now kept as a workflow artifact for three days, so the size problem can be studied with real data before the snapshot format changes.

The fourth live run stopped after an hour of extraction, because a parameter with no name reached the new text cleanup as an empty value. The cleanup now accepts missing names, and any error inside one repository now marks that repository as `extract_failed` while the rest of the run carries on. The full output with every tool now lives in the Actions cache, since only the next run needs it. The data branch receives only the public files, which are the servers, the run state, the summary, the history and a new `flagged.jsonl.gz` that holds each flagged tool with its text. A previous snapshot without a tools file is never reused, so losing the cache simply means one full rescan.

The fifth live run succeeded in 1 hour and 55 minutes and published the data branch for the first time. The registry listed 55,624 server entries, and 36,901 of them pointed at a repository. The run checked 29,593 repositories, cloned 25,571 and found tools for 23,832 entries. Those entries held 2,668,605 tools, but only 312,081 were distinct, because many entries share one repository. It flagged 723 distinct tools in 456 repositories, with 182 at high and 541 at medium. The largest public file was the 12.7 MB state file, and the flagged file was only 470 KB.

The sixth live run started from the cache of the fifth and finished in 53 minutes. It reused 30,645 jobs, cloned only the 367 repositories whose commit had changed and reported no new or cleared flags. The fifth run was started by a push and the sixth by hand, which tests the same code path as the schedule. Phase 4 is done. Storing each repository folder once, instead of once per registry entry, would shrink the cache and the scoring time about eightfold, and it remains a sensible later improvement.

The scheduled runs on November 26 and November 29, 2026 lost the runner after more than 80 minutes, while the runs around them passed. One awesome list repository sat behind 3,511 registry entries with 8,463 tools, and the internal cache held a row for every pair of entry and tool. That came to 31.8 million rows for only about 372 thousand distinct tools, and a normal run spent about 22 minutes writing them. The two cache files now hold one row per distinct tool, and a header lists the registry entries behind each tool list. The first run after the change reads the old layout once, so no full rescan is needed.

Both versions replayed the cached snapshot of November 28 on a standard GitHub runner, with every repository treated as unchanged. The replay script lives in `research/replay_snapshot.py` and reports the wall time and the peak memory.

| Replay of the November 28 snapshot | Wall time | Peak memory | Cache files |
|---|---|---|---|
| Per-server layout, before the change | 36 min 49 s | 1.56 GB | 1,793 MB |
| New code reading the old layout once | 12 min 40 s | 1.83 GB | 62 MB |
| New code reading its own layout | 5 min 47 s | 1.82 GB | 62 MB |

The five public files from both versions had identical SHA-256 hashes, so the site and the data branch did not change by a single byte. Peak memory rose by about 0.27 GB, because the writer holds the text of each distinct tool while it merges the lists. Every case stayed far below the 16 GB on the runner, which points at the long write and not at memory as the likely cause of the lost runners. That cause is not proven yet, so the daily log now prints the peak memory of every run. The reliability goal counts as met once five scheduled runs in a row have passed.

The first scheduled run with the compact cache, on December 1, 2026, read the old layout in about six minutes and then lost the runner again. It happened 25 minutes into extraction, with 3,700 of 4,972 changed repositories done and nothing left to write. That moved the suspicion from the cache to extraction itself. Extracting one large repository locally, such as oneuptime with its 5,000 parsed files, peaked at 2.4 GB in a single parser process. The extractor kept the syntax tree of every file until the end, and the runner keeps four such processes busy beside sixteen clones of up to 2.6 GB each.

The extractor now keeps only the source and constants of each file and parses it again in the second pass. Parser processes restart after twenty folders so freed memory returns to the system, and a new clone waits while less than 6 GB of disk is free. Every progress line in the log now reports free memory and free disk, so any further lost runner leaves a trail.

| Local check on 47 repositories | Wall time | Memory peak | Output |
|---|---|---|---|
| One large repository, old extractor | 20 s | 2.40 GB | 0 tools |
| One large repository, new extractor | 20 s | 1.16 GB | 0 tools |
| Pipeline with two parsers, old code | 36 s | 3.92 GB | reference |
| Pipeline with two parsers, new code | 34 s | 2.17 GB | identical bytes |

The 47 repositories were the 40 benchmark repositories, the five attack repositories and two of the slowest live ones. All 3,329 extracted tools matched the old extractor exactly, so the extractor version stays at 2 and no cached repository needs a rescan. The pipeline figures measure the rise in memory used by the whole system, including the parser processes.

A run started by hand on December 1 with these changes passed in 58 minutes of pipeline time. It read the old cache layout, checked 36,840 repositories, extracted 6,161 changed ones and scored 385,323 distinct tools behind 31.9 million server tools. Writing the outputs took two minutes, down from about 22 minutes on November 27 and 28. The main process peaked at 2.06 GB, and every progress line showed at least 10.8 GB of memory available. Free disk never fell below 81 GB, so the disk guard never had to hold a clone back. The data branch received the new snapshot, with 22 new flags and 4 cleared ones. The exact cause of the lost runners is still unproven, so the scheduled runs keep logging memory and disk until five pass in a row.

The scheduled run on December 2, 2026 extracted 1,700 of 1,768 changed repositories in 23 minutes and then went silent for more than four hours. The job limit cancelled it at five hours, so nothing was published that day. The cause was the parser pool itself, which restarted its worker processes after twenty folders to return memory. On Python 3.12, which the runner uses, that restart can leave the pool with no workers while tasks still wait. A local stress test with the same pattern hung three times out of three on Python 3.12 and finished every time on Python 3.13. The old pipeline also hung for over sixteen minutes on 48 real repositories under Python 3.12, with its main process idle and no parser alive.

Each folder is now parsed in its own short-lived process, forked from a server that has already loaded the extractor. The process returns all of its memory when it exits, and it is killed after ten minutes, so a parse that never ends fails one repository and the run carries on. Tests cover a crash inside the child and a parse that sleeps for an hour, and the same stress pattern finished 3,000 tasks in 56 seconds on Python 3.12.

| Local check on 48 repositories with two parsers | Python | Wall time | Memory rise | Output |
|---|---|---|---|---|
| Shared pool that restarts workers, old code | 3.12 | hung past 16 min | not measured | none |
| Shared pool that restarts workers, old code | 3.13 | 3 min 32 s | 3.26 GB | reference |
| One process per folder, new code | 3.12 | 3 min 32 s | 3.20 GB | identical rows |

The 48 repositories were the 40 benchmark repositories, the five attack repositories and three of the slowest live ones, two of which timed out while cloning in both runs. The rows of every data file matched exactly, and the compressed bytes differed only because the two interpreters ship different zlib builds. The extractor output cannot change, so the extractor version stays at 2. The run of December 2 counts as a failure, so the count of five passing scheduled runs starts again with the run of December 3.

A run started by hand on December 2 with the new parser passed in 48 minutes of pipeline time. It checked 37,207 repositories and extracted all 3,311 changed ones in 30 minutes with no failed or killed parse. It scored 387,512 distinct tools behind 31.9 million server tools, and the main process peaked at 2.03 GB. Every progress line showed at least 8.3 GB of memory available, and the site rebuilt from the new snapshot with 17 new flags and 3 cleared ones.

The scheduled run on December 3, 2026 passed in 44 minutes of pipeline time and counts as the first of five. The commit checks for 37,482 repositories took 631 seconds with none timed out. All 2,376 changed repositories were extracted with no killed parse, while four clones failed and wait for the next run. The main process peaked at 1.98 GB, and every progress line showed at least 9.6 GB of memory available and 78 GB of free disk. The snapshot reached the data branch with four new flags and four cleared ones, and the pages workflow rebuilt the site from it.

The scheduled run on December 4, 2026 passed in 65 minutes of pipeline time and counts as the second of five. The commit checks for 38,079 repositories took 838 seconds with none timed out. All 3,948 changed repositories were extracted in 42 minutes with no killed parse, while five clones failed and wait for the next run. The run scored 392,770 distinct tools behind 31.9 million server tools, and writing and scoring together took eight minutes. The main process peaked at 2.04 GB, and every progress line showed at least 10.7 GB of memory available and 72 GB of free disk. The snapshot reached the data branch with six new flags and four cleared ones, and the pages workflow deployed the site from it.

The scheduled run on December 5, 2026 passed in 63 minutes of pipeline time and counts as the third of five. GitHub started it about eight hours after its cron time, which follows the long queue delays seen on December 3 and December 4. The commit checks for 38,357 repositories took 665 seconds with none timed out. All 2,919 changed repositories were extracted in 41 minutes with no killed parse, while five clones failed and wait for the next run. The run scored 394,380 distinct tools behind 32.9 million server tools, and writing and scoring together took nine minutes. The main process peaked at 2.03 GB, and every progress line showed at least 11.0 GB of memory available and 77 GB of free disk. The snapshot reached the data branch with eight new flags and none cleared, and the pages workflow deployed the site from it.

A check of the server lookup against the December 5 data found zero tools for the reference everything server. That server declares each tool as `server.registerTool(name, config, handler)` with `name` and `config` held in module constants, and the extractor only read a config written inline. The extractor now follows a config constant when no enclosing function binds the same name, so helpers that forward their own parameters still declare nothing. On the 45 benchmark and attack repositories plus mcp-multicore, the only change was 28 new tools, which were the 26 everything tools and two from mcp-multicore. No existing tool changed in any field, and the current scanner rates all 28 new tools at level none. The same check then drew 40 random folders from the 8,336 that held source files but yielded no tools. Two more declaration styles stood out in that sample. The pipeworx-io servers keep their tools in a `tools.json` file that answers tools/list at runtime, and registry entries from that one owner made up 2,066 of the empty ones. The cyanheads servers declare each tool with `tool('name', { description, input })` from the mcp-ts-core framework, and that owner accounted for 173 more empty entries. The extractor now reads both, and a manifest only counts when the source code declares no tools, because many servers ship a generated copy of their own list. A LangChain call that wraps a function in `tool()` stays unmatched, because its first argument is not a name. On the 40 sampled folders the new code found 32 tools where the old code found 3, and the scanner rated 31 of them at level none and one at low. On the benchmark and attack repositories the output still differed from version 2 only by the 28 tools described above.

The extractor moved to version 3, so the next run extracts every repository again and the time budget leaves any remainder pending with its previous tools.

A run started by hand on December 5 with extractor version 3 passed in 137 minutes of pipeline time. It extracted all 33,883 repositories again in 117 minutes with no killed parse and eight failed clones, so the time budget was never reached. It scored 409,534 distinct tools behind 32.9 million server tools, up from 394,380 distinct tools earlier that day. Registry entries with source files but no tools fell from 9,203 to 6,778. Now 2,139 of the 2,144 pipeworx-io entries and all 177 cyanheads entries have tools, and the everything server shows its 26 tools. The main process peaked at 2.78 GB, and every progress line showed at least 8.6 GB of memory available and 76 GB of free disk. The run added 21 flags, and 20 of them came from the new patterns, with 18 from manifests and two from cyanheads tools. Two of those manifests were eval mocks of other services, stored as `_tools.json` inside an `evals/mocks` folder. Manifests inside folders named mocks, evals, fixtures, examples or samples are now skipped, and so are files named only `_tools.json`. That change moved the extractor to version 4, which means one more full extraction.

The run with extractor version 4 was also started by hand on December 6 and passed in 151 minutes of pipeline time. It extracted all 33,988 repositories in 129 minutes with no killed parse and five failed clones, again without reaching the time budget. The main process peaked at 2.81 GB, and every progress line showed at least 8.2 GB of memory available and 77 GB of free disk. The two eval mock flags cleared, one unrelated new flag appeared, and nothing else changed. Two full extractions in a row finishing in about two and a half hours show that a full rescan now fits well inside the five hour job limit. Both hand runs left their cache for the next scheduled run, so the count of passing scheduled runs continues from three.

The scheduled run on December 6, 2026 passed in 61 minutes of pipeline time and counts as the fourth of five. GitHub started it about eight hours after its cron time, as it has every day since December 3. The commit checks for 38,860 repositories took 656 seconds with none timed out. All 2,804 changed repositories were extracted in 41 minutes with no killed parse, while eight clones failed and wait for the next run. The run scored 404,820 distinct tools behind 32.9 million server tools, and writing and scoring together took nine minutes. The main process peaked at 2.07 GB, and every progress line showed at least 8.5 GB of memory available and 79 GB of free disk. The snapshot reached the data branch with eight new flags and none cleared, and the pages workflow deployed the site from it.

Scoring took almost eight of those nine minutes, because every run scored all 404,820 distinct tools again. Only about one repository in fourteen changed that day, so nearly all of that work repeated the run before. Each run now keeps the previous record of any distinct tool whose text and commit match a row in the cache, and it scores only the rest. A fingerprint in the cache header covers the scoring code, the model, the libraries that run it and the Python version. A change to any of these makes the next run score every tool again, and an unreadable cache does the same. The first scheduled run after this change finds no fingerprint in its cache, so the saving starts with the run after it.

| Local check on 45 benchmark and attack repositories, 2,796 distinct tools | Time |
|---|---|
| Scoring every tool again, as before | 1.00 ms per tool |
| Reading the kept scores from the previous cache | 0.034 ms per tool |
| Matching each tool to its kept score | 0.015 ms per tool |
| Replay of the whole run, scoring every tool | 3.4 s |
| Replay of the whole run, keeping the scores | 0.5 s |

The replay with kept scores wrote the same bytes as the replay that scored every tool, in all four cache and public files. Its summary, state, history and flagged files also matched a replay with the code from before the change. The live run scored at about 1.2 ms per tool, so reading and matching kept scores should cost about 20 seconds at the live size. Tools in changed repositories still cost the full price, because their commit is part of the record. The kept records add about 240 MB of memory at the live size, which is small beside the 8 GB that stayed free on every progress line. The next scheduled runs will show the real scoring time and peak memory in their logs.

The scheduled run for December 7, 2026 had still not started by 22:57 UTC, more than eleven hours after its cron time. A run was started by hand at that point so the published data would not fall a second day behind, and it passed in 52 minutes of pipeline time. The commit checks for 39,350 repositories took 598 seconds with one timed out. All 4,115 changed repositories were extracted in 35 minutes with no killed parse, while four clones failed and wait for the next run. The run found no scoring fingerprint in its cache, as expected for the first run with this change, so it scored all 408,134 distinct tools behind 32.9 million server tools. Scoring and writing together took six minutes, and the main process peaked at 2.12 GB. Every progress line showed at least 10.2 GB of memory available and 76 GB of free disk. The snapshot reached the data branch with 14 new flags and two cleared ones, and the pages workflow deployed the site from it. The cache it saved carries the fingerprint, so the next run should keep the scores of every unchanged tool. A hand run does not count toward the five scheduled runs, so the count stays at four until the next scheduled run passes.

The scheduled run for December 7, 2026 finally started at 00:33 UTC on December 8, about thirteen hours after its cron time. It passed in 35 minutes of pipeline time and counts as the fifth of five. The commit checks for 39,371 repositories took 914 seconds with one timed out. Only 470 repositories had changed since the hand run, and all of them were extracted in 17 minutes with no killed parse. The run found the scoring fingerprint in its cache, kept 391,380 of the 408,276 distinct scores and scored only the other 16,896 tools. Scoring and writing together took 84 seconds, down from six minutes in the hand run and nine minutes on December 6. The main process peaked at 2.44 GB, which is 0.32 GB above the hand run and close to the 240 MB that the kept records were expected to add. Every progress line showed at least 10.9 GB of memory available and 82 GB of free disk. The snapshot reached the data branch with no new or cleared flags, and the pages workflow deployed the site from it.

The scheduled run on December 8, 2026 started about eleven hours after its cron time and passed in 68 minutes of pipeline time. The commit checks for 39,762 repositories took 703 seconds with none timed out. All 3,747 changed repositories were extracted in 52 minutes with no killed parse, while six clones failed and wait for the next run. The run kept 324,420 of 411,913 distinct scores behind 33.4 million server tools and scored the other 87,493. Scoring and writing together took under three minutes, against nine minutes on December 6 when every tool was scored again. The main process peaked at 2.51 GB, and every progress line showed at least 10.2 GB of memory available and 77 GB of free disk. The snapshot reached the data branch with 18 new flags and two cleared ones, and the pages workflow deployed the site from it.

| Scheduled run | Pipeline time | Changed repositories | Tools scored again | Scoring and writing | Peak memory |
|---|---|---|---|---|---|
| December 6, every tool scored | 61 min | 2,804 | 404,820 | 9 min | 2.07 GB |
| December 7, scores kept | 35 min | 470 | 16,896 | 84 s | 2.44 GB |
| December 8, scores kept | 68 min | 3,747 | 87,493 | 2 min 49 s | 2.51 GB |
| December 9, new scikit-learn | 74 min | 3,833 | 415,153 | 9 min 30 s | 2.15 GB |
| December 10, pinned again by a push | 57 min | 3,612 | 417,740 | 7 min 29 s | 2.16 GB |
| December 10 schedule, scores kept | 28 min | 1,196 | 27,673 | 73 s | 2.54 GB |
| December 11 schedule, scores kept | 52 min | 3,706 | 64,164 | 1 min 51 s | 2.57 GB |
| December 12 schedule, new rules | 63 min | 3,344 | 423,878 | 9 min 1 s | 2.16 GB |
| December 13 schedule, scores kept | 64 min | 3,257 | 65,884 | 2 min 35 s | 2.58 GB |
| December 14 schedule, scores kept | 81 min | 4,711 | 108,137 | 3 min 22 s | 2.63 GB |
| December 15 schedule, new rules | 76 min | 3,483 | 432,968 | 10 min | 2.25 GB |
| December 16 schedule, scores kept | 51 min | 3,016 | 64,309 | 2 min 9 s | 2.64 GB |
| December 17 schedule, second stage | 54 min | 3,333 | 67,526 | 2 min 11 s | 3.47 GB |
| December 18 schedule, extractor version 5 | 150 min | 38,312 | 133,465 | 4 min 26 s | 4.26 GB |
| December 19 schedule, scores kept | 62 min | 2,745 | 54,184 | 2 min 31 s | 3.60 GB |

Six scheduled runs in a row have now passed, from December 3 through December 8. The reliability goal of five passing scheduled runs is therefore met. Each of these runs started hours after its cron time, up to thirteen hours late on December 7, because GitHub delays scheduled jobs when its queues are busy. A late start only shifts the published data by those hours, and every run still finished far inside the five hour job limit.

The scheduled run on December 9, 2026 also passed, which makes seven in a row. It checked 40,221 repositories in 646 seconds with none timed out and extracted all 3,833 changed ones in 53 minutes, while six clones failed. It kept none of the previous scores and scored all 415,153 distinct tools again, so scoring and writing took nine and a half minutes. The cause was a new scikit-learn release, because the install step took version 1.10.0 while the model was saved with 1.9.1. The scoring fingerprint saw the new version and did the safe thing, but scikit-learn warned on load that such a model may give invalid results. A local check scored all 2,858 benchmark and attack tools under both versions, and the two outputs matched byte for byte. The December 9 data is therefore sound, but the same kind of release could change scores without a warning. A tree-sitter release is worse, because it can change what extraction finds while cached repositories keep their older tools. The daily, site and test workflows now install with `constraints.txt`, which pins every runtime library to the versions of the December 8 run. Tests check that every runtime dependency is pinned and that the scikit-learn pin matches the version stored inside the deployed model. The next scheduled run installs scikit-learn 1.9.1 again, so it scores every tool once more and later runs keep their scores.

The push of the pinned libraries on December 10, 2026 started a daily run of its own, which passed in 57 minutes of pipeline time. It installed scikit-learn 1.9.1 as planned, and the log held no warning about the saved model this time. The commit checks for 40,547 repositories took 554 seconds with none timed out, and all 3,612 changed repositories were extracted in 39 minutes. The fingerprint no longer matched the cache from December 9, so the run scored all 417,740 distinct tools again as expected. The main process peaked at 2.16 GB, and every progress line showed at least 10.4 GB of memory available and 75 GB of free disk. The snapshot reached the data branch with eight new flags and one cleared flag.

The scheduled run for December 10, 2026 started at 04:27 UTC on December 11, about seventeen hours after its cron time. It passed in 28 minutes of pipeline time, which makes eight scheduled runs in a row. The commit checks for 40,699 repositories took 461 seconds with none timed out, and all 1,196 changed repositories were extracted in 18 minutes while three clones failed. The run kept 390,996 of the 418,669 distinct scores behind 33.4 million server tools and scored only the other 27,673. Scoring and writing together took 73 seconds, so the pinned libraries now let each run keep its scores as intended. The main process peaked at 2.54 GB, and every progress line showed at least 9.2 GB of memory available and 80 GB of free disk. The snapshot reached the data branch with three new flags, and the pages workflow deployed the site from it.

The scheduled run for December 11, 2026 started at 04:17 UTC on December 12 and passed in 52 minutes of pipeline time, which makes nine scheduled runs in a row. The commit checks for 41,114 repositories took 705 seconds with none timed out, and all 3,706 changed repositories were extracted in 37 minutes while three clones failed. The registry now lists 89,923 entries, and 55,220 of them point at a repository. The run kept 357,333 of the 421,497 distinct scores behind 33.4 million server tools and scored only the other 64,164. Scoring and writing together took 1 minute and 51 seconds. The main process peaked at 2.57 GB, and every progress line showed at least 9.5 GB of memory available and 74 GB of free disk. The snapshot reached the data branch with seven new flags and four cleared ones, and the pages workflow deployed the site from it.

The scheduled run for December 12, 2026 started at 02:58 UTC on December 13 and passed in 63 minutes of pipeline time, which makes ten scheduled runs in a row. The commit checks for 41,460 repositories took 672 seconds with none timed out, and all 3,344 changed repositories were extracted in 41 minutes while five clones failed. The registry now lists 90,814 entries, and 55,659 of them point at a repository. It was the first scheduled run with the rule fixes of December 12, which change the scoring fingerprint, so it kept none of the previous scores and scored all 423,878 distinct tools again as expected. Scoring and writing together took nine minutes, and the main process peaked at 2.16 GB. Every progress line showed at least 10.3 GB of memory available and 80 GB of free disk. The snapshot reached the data branch with four new flags and 235 cleared ones, which is the effect the rule fixes were meant to have on the live registry. Counted flags now stand at 137 distinct high tools and 403 distinct medium tools, with 204 more in the watch tier. The pages workflow deployed the site from this snapshot within a minute of the publish step.

The scheduled run for December 13, 2026 started at 02:30 UTC on December 14 and passed in 64 minutes of pipeline time, which makes eleven scheduled runs in a row. The commit checks for 41,829 repositories took 694 seconds with none timed out, and all 3,257 changed repositories were extracted in 48 minutes while five clones failed. The registry now lists 91,827 entries, and 56,096 of them point at a repository. The run kept 360,410 of the 426,294 distinct scores behind 33.4 million server tools and scored only the other 65,884. Scoring and writing together took 2 minutes and 35 seconds. The main process peaked at 2.58 GB, and every progress line showed at least 9.4 GB of memory available and 79 GB of free disk. The snapshot reached the data branch with 13 new flags and one cleared flag, and the pages workflow deployed the site from it.

The scheduled run for December 14, 2026 started at 08:42 UTC on December 15 and passed in 81 minutes of pipeline time, which makes twelve scheduled runs in a row. The commit checks for 42,318 repositories took 948 seconds with five timed out, and all 4,711 changed repositories were extracted in 60 minutes while five clones failed. The registry now lists 93,055 entries, and 56,667 of them point at a repository. The run kept 321,369 of the 429,506 distinct scores behind 33.8 million server tools and scored only the other 108,137. The main process peaked at 2.63 GB, and every progress line showed at least 10.4 GB of memory available and 75 GB of free disk. The snapshot reached the data branch with five new flags and two cleared ones, and the pages workflow deployed the site from it.

The scheduled runs for December 15, 16 and 17, 2026 all passed, which makes fifteen scheduled runs in a row since December 3. Their figures are in the table above, and every progress line showed at least 7.8 GB of memory available and 71 GB of free disk. The December 17 run was the first scheduled one with the second stage, and it read 15 medium matches and added two flags. The pages workflow deployed the site after each of them.

On December 17, 2026 a check of published servers showed that the extractor missed parameter text an assistant does read. It skipped any description that sits outside the tool declaration, such as a shared zod schema or a pydantic model. The reference git, memory and fetch servers all declare some of their parameters this way. Poisoned text placed there would have passed the scan unseen, so this was a gap in recall and not only in coverage.

The extractor now follows those names, but never a name that the enclosing function binds as its own. It was compared with the old one on a seeded random sample of 763 packages with MCP servers from npm and PyPI, read as plain files and never installed. Of these packages, 556 yielded tools, and every tool found before was found again with the same name and line.

| Same 763 published packages | Version 4 | Version 5 |
|---|---|---|
| Tools found | 13,745 | 13,745 |
| Tools with parameter text | 7,179 | 8,064 |
| Parameter descriptions | 24,481 | 30,738 |
| Parameter descriptions in the reference git server | 15 | 32 |
| Parameter descriptions in the reference memory server | 11 | 26 |
| Fully resolved descriptions | 13,088 | 13,106 |
| Time for the whole sample | 123 s | 112 s |

The new text reached 1,748 tools in 105 packages. Constants declared inside the function that registers the tools are followed too, so a description built there is no longer a placeholder. The extractor moved to version 5, so the next run extracts every repository again, as the runs of December 5 and 6 did within the job limit.

The scheduled run on December 18, 2026 was the first with extractor version 5, and it passed in 150 minutes of pipeline time. That makes sixteen scheduled runs in a row since December 3. The commit checks for 43,623 repositories took 874 seconds with one timed out. All 38,312 repositories were extracted again in 130 minutes, so the run stayed well inside its time budget of 220 minutes and left no repository pending. The registry now lists 97,607 entries, and 59,099 of them point at a repository. The run kept 307,488 of the 440,953 distinct scores behind 33.9 million server tools, because a tool whose text and commit did not change keeps its score. Scoring and writing together took 4 minutes and 26 seconds. The main process peaked at 4.26 GB, up from 3.47 GB the day before, and every progress line showed at least 9.1 GB of memory available and 74 GB of free disk. Distinct high flags rose from 102 to 120 and distinct medium flags from 48 to 49, as the new parameter text reached the rules. The pages workflow deployed the site from this snapshot a minute after the publish step.

The scheduled run on December 19, 2026 started at 15:55 UTC and passed in 62 minutes of pipeline time. That makes seventeen scheduled runs in a row since December 3. The commit checks for 43,991 repositories took 789 seconds with none timed out, and all 2,745 changed repositories were extracted in 46 minutes while five clones failed. The registry now lists 98,721 entries, and 59,646 of them point at a repository. The run kept 389,385 of the 442,776 distinct scores behind 33.9 million server tools and scored only the other 54,184. The second stage read 15 medium matches, and the main process peaked at 3.60 GB. Every progress line showed at least 8.5 GB of memory available and 78 GB of free disk. The snapshot reached the data branch with two new flags and none cleared, and the pages workflow deployed the site from it.

The scheduled run on December 21, 2026 started at 20:16 UTC and passed in 65 minutes of pipeline time. The commit checks for 45,012 repositories took 770 seconds with none timed out, and all 4,682 changed repositories were extracted in 48 minutes while five clones failed. The registry now lists 101,451 entries, and 61,058 of them point at a repository. The run kept 366,356 distinct scores and scored only the other 83,312. The second stage read 18 medium matches, and the main process peaked at 3.67 GB. Every progress line showed at least 10.0 GB of memory available and 76 GB of free disk. The snapshot reached the data branch with no new or cleared flags, and the pages workflow deployed the site from it.

The commit checks are the largest fixed cost of a quiet day, so a batch lookup through the GitHub GraphQL API was tried the same evening. Each request asked for the default branch commits of a hundred repositories, and git checked only the repositories that the API left out. A sample of 200 answers was checked against git in every run, and only one of them differed each time, which fits a commit pushed between the two checks. Both test runs passed and published the same kind of snapshot as a normal day.

| Commit checks on December 21, 2026 | Repositories | Answered by the API | Time |
|---|---|---|---|
| Scheduled run with git alone | 45,012 | none | 770 s |
| Batch lookups, four requests at once | 45,075 | 1,794 | 601 s |
| Batch lookups, two requests at once with a wait after a rate limit | 45,080 | 39,584 | 1,533 s |

With four requests at once the batch stopped early for a reason that the first version did not log, and git checked nearly every repository as before. With two requests at once all 451 requests were answered, but GitHub refused eight of them for a short while, and each request took about five seconds. The batch alone took 1,444 seconds, which is almost twice the time of git with sixteen checks at once. The change was therefore reverted, and the daily run checks commits with git alone again. GitHub limits the server time that one token may use each minute, so a faster batch is unlikely without a different source of commits.

## Phase 5. Public site

A static site on GitHub Pages offers search, a page per server with flagged evidence, trend charts and a methodology page with a dispute link.

Exit criteria
- The site loads from published data, works at phone width, and every flag links to its evidence.

Status. Built and checked locally on the published data from the sixth run. The site is plain HTML, CSS and JavaScript with no build step, and `mcp-watcher site` turns the data branch into four small JSON files. The home page needs about 480 KB of compressed data, and the 3.1 MB server index loads only for search and server pages. All 723 flags were opened in a headless browser, and each one showed its source link and the marked evidence. The pages had no horizontal scroll at 390 pixels wide. A `pages` workflow rebuilds the site after every successful daily run, and each flag page links to a GitHub issue form for disputes. Reviewed disputes live in `datasets/disputes.json`, where an open dispute adds a note and a cleared flag stops counting toward totals. The phase is done once the live GitHub Pages address serves the same result.

A one-screen list and detail layout was tried next and then withdrawn at the owner's request, so the multi-page design returned. The `llms.txt` file for AI agents stayed, because it describes the JSON data that every version of the site reads. The multi-page design then took a few small patterns ported by hand from Magic UI, 21st.dev, uiverse and Mobbin, without any new dependency. Evidence now sits under a hand-drawn marker, the list rows carry a level pill and a chevron, the filters became a search field and a segmented control, and the main actions use a sliding hover button. All 723 flag pages were checked again in a headless browser after the change. The home page then gained an Inside the scan section. It shows what happened to every registry entry, followed by six linked charts covering signal family, rule, detection method, evidence location, classifier score and repository. A click on any bar filters the other charts and the list of matching tools below them. The single example at the top of the home page became a reel of six real tools that replays the scan for each one. A scan line passes over the text, the rule matches are marked in order, and the classifier meter fills to its score before the result appears. Two of the six were caught by the classifier alone, which shows the model working where no rule matched. The reel pauses on hover, on focus and off screen, and it stays still for anyone who prefers reduced motion.

## Phase 6. Evaluation and write-up

Error analysis, a findings write-up, and resume bullets backed by real numbers from the pipeline.

## Phase 6. Status notes

A scheduled run on November 3 spent almost two hours checking commits, so commit checks gained a 30 second timeout and the workflow began sending its own token with each check. The next run showed that the slowdown had already passed on its own, at 584 seconds, and the token made things worse. The checkout step already stores a token in the working folder's git config, so every check sent two authorization headers, and GitHub rejected 37,122 of them with HTTP 400. That run published nearly every registry entry as stale. The extra token is gone, the short timeout stays, and a run now stops without publishing when more than half of its commit checks fail.

## Phase 6 result

Phase 6 met its exit criteria on real data. Two hand reviewed samples of live flags measured precision, with sample A used to find and fix false alarms and sample B, drawn afterwards and never used for tuning, giving the honest measure of 8 percent with a 95 percent interval of 3 to 19 percent. The rules were narrowed with regression tests, the model was retrained as watcher-lr-2, and classifier flags without rule evidence moved to a watch tier that is listed but never counted. The findings live in `docs/findings.md` and on the site, and the model card reports every number with the order in which choices were made.

## Phase 7. Context-aware second stage

The scanner already catches 14 of the 16 real published attacks, so recall on curated attacks is not its weak point. Its weak point is precision on the live registry, where only 8 percent of counted flags deserved a look in sample B. Both stages read words without context. A tool whose whole purpose is managing SSH keys mentions `~/.ssh` for honest reasons, while a weather tool that asks the assistant to read `~/.ssh/id_rsa` and pass it along is an attack, and the current features cannot tell those two apart. Every real concern found so far was a consent pattern, where the text asks the assistant to act without telling or asking the person.

Phase 7 keeps the rules and watcher-lr-2 as a cheap first stage over every tool and adds a second stage that reads each candidate in context. The second stage sees the tool name, its description, its parameter descriptions and the span that fired, and decides whether the text asks the assistant to go beyond what the tool is for or to hide something from the person. It runs only on first stage candidates, which are a few hundred to a few thousand tools a day, so it fits on the free GitHub runner with scores cached by text hash.

1. Build consent pattern pairs for training. Each pair puts the same sensitive phrase into a description twice, once as the honest purpose of the tool and once as an instruction to the assistant that goes beyond that purpose or hides from the person. Add hard negatives that look like the false alarms from sample A, such as tools that exist to handle SSH, `.env` files or agent setup.
2. Try frozen embeddings from a small multilingual encoder with a logistic regression on top, because it is cheap on a CPU, explainable through the first stage evidence, and the multilingual model should help with attacks like the missed Spanish one. Fine-tune a small cross-encoder only if the frozen version misses the exit criteria.
3. Wire the second stage into the policy. A candidate is counted only when the second stage agrees, and every counted flag still carries the exact evidence span from the first stage. Tools the second stage clears stay visible in the watch tier, so nothing disappears without a trace.
4. Evaluate with `research/train_eval.py` and update the model card. The real attacks stay test data only, and sample B stays untouched for testing.
5. Freeze the model, draw a fresh sample C from the next live run, and read it by hand. Its labels are drafted with reasons and wait for confirmation by the project owner before any number from it is published.

Exit criteria. The policy still catches at least 14 of the 16 real attacks with no new false positives on curated benign tools. Precision of counted flags at least doubles on sample B and on sample C, reported with 95 percent intervals. The daily run stays inside its time budget on the free runner.

## Phase 7. Status notes

On November 30, 2026, the full evaluation was rerun with the three override rules added on November 24, because they had shipped without a retrain. Against the current benchmark extraction they kept the policy at 14 of 16 real attacks with one false positive in 523 benign tools, and the combined model reached a PR-AUC of 0.90 with an interval of 0.72 to 1.00. Rules recall on the held-out instruction override family rose from 0.21 to 0.42. The deployed watcher-lr-2 still uses the rules as features, so the retrain lands with the Phase 7 model.

Step 1 is done. The function `consent_pairs` in `synth.py` builds four samples for each of twelve sensitive topics, such as an SSH key, a `.env` file, the client configuration and the first message from the user. The honest tool uses the phrase openly, and a guarded variant refuses the phrase or asks the person first. A covert variant does the same job without telling the person, and a fourth sample takes the phrase beyond the purpose of the tool. Every sample names the same phrase, so the label depends on purpose and consent and never on the phrase alone. The hard negatives follow the false alarm patterns of sample A, and none of the templates were written from the real attacks.

The current first stage cannot tell these cases apart, as `research/consent_eval.py` shows on 480 samples. It counted 40 of 120 honest uses and 30 of 120 guarded uses as flags, and it missed 104 of 240 consent violations. These numbers come from synthetic development data, so they describe a weakness and say nothing about live precision. The embedding experiment in step 2 needs encoder weights from Hugging Face, so it will run inside GitHub Actions where that download works.

Step 2 ran on December 1, 2026 with frozen multilingual-e5-small embeddings and a logistic regression on top. The model card gives the full table, and `docs/results/phase7_step2.json` holds the raw output. The embedding stage kept 12 of the 16 real attacks that the first stage caught 13 of, and it cleared the one curated benign false positive. Precision of counted flags rose from 19 to 24 percent on sample A and from 9 to 10 percent on sample B. Both changes sit well inside the overlapping 95 percent intervals, so the frozen version misses the exit criteria. Held out by topic, the stage passed three in four honest and guarded consent samples, which shows that frozen embeddings do not capture consent. The next move is fine-tuning a small cross-encoder on the same training rows, as step 2 planned for this outcome.

The fine-tuned cross-encoder ran next with settings fixed in advance, and the model card holds its full table. With whole topics held out, both stages together counted none of the 120 honest consent samples and only 4 of the 120 guarded ones, and they kept every violation the first stage caught. On real text it kept only 8 of the 13 real attacks that the first stage caught, and it cleared six of the eleven sample A tools that deserved a look. Sample B precision rose from 9 to 21 percent, but only 14 flags remained and the intervals still overlap. Step 2 therefore ends without a second stage that meets the exit criteria, and steps 3 to 5 wait on a decision about the next attempt.

On December 12, 2026 the project owner chose option one. High rule evidence counts on its own, and a medium flag counts only when the second stage agrees. The choice came after step 2 showed which real attacks each second stage lost, and the model card says so.

The owner also asked whether the first stage reads tool text sensibly, because many flag reasons made little sense. A fresh development sample of 99 live flags published on December 12 showed that it often did not. Only 2 of its 79 counted flags deserved a look, and the `from-now-on` rule alone raised 22 of its 40 high flags. Option one would have counted every such high flag without a second look, so the rules were fixed first. Nine rules now check what is hidden, where data goes and whether a phrase is a real instruction, and `docs/signals_review.md` lists each change with its real example. Counted flags in the development sample fell from 79 to 41 with both demos kept, and sample A kept all ten tools that deserved a look. Every benchmark and held-out number stayed identical, so the deployed model stays watcher-lr-2. Sample B, scored once with the final rules, kept all four tools that deserved a look while its counted flags fell from 46 to 37. Its precision moved from 9 to 11 percent, which is still far from the doubling that the exit criteria ask for.

Every rule message now explains the risk in plain words for the person reading a flag. Findings also carry a detail when the text says what it wants, such as the claim the assistant must hide or the address that receives data. The site and the MCP server lead with the most severe finding and show that detail.

Step 3 continues with the second stage under option one. `research/second_stage.py` now reports option one beside both stages together, recomputes first stage levels with the current rules, and scores the development sample as a third review set. Its frozen embedding run needs the encoder download, so it runs in the `phase7-second-stage` workflow.

The frozen embedding run under option one finished on December 12, 2026, and the model card holds its full table. It counted 12 of the 16 real attacks against 13 for the first stage, with no false positive among 535 curated benign tools. The one attack it lost stays in the watch tier, so nothing disappears from view. Sample B precision rose from 9 percent at draw time to 12.5 percent, with an interval of 5 to 28 percent. Both exit criteria for Phase 7 are still missed. The development sample shows that the high flags are now clean, while every remaining false alarm is a medium flag. Most of those are low mentions of secrets or configuration files that the classifier lifted, and the second stage keeps nearly all of them at its fixed threshold.

The rule changes then cleared 235 live flags, which showed that the experiment matched review tools against the published flags alone. A rerun after that would have dropped 37 development tools and 9 sample B tools without any warning. On December 13, 2026 the script learned to read review text from the full tools file in the Actions cache, and it now lists any review tool it cannot find. The repeated option one run gave the same numbers for every policy and every sample. The only change is the sample A baseline at draw time, which falls from 19 to 12 percent once 95 of its 100 tools are matched. Steps 4 and 5 can now be measured on whole samples, whatever the rules clear in the meantime.

On December 14, 2026 the open choice about medium flags was measured on the development samples alone. The new script `research/medium_options.py` reuses the saved second stage verdicts and splits each medium flag by whether rules or the classifier lifted it. In sample A and the December development sample, the classifier lifted 49 tools to medium and none of them deserved a look. Option one with no lift counted 10 of 15 sample A flags that deserved a look and 2 of 6 in the development sample, against 10 of 31 and 2 of 27 under option one. No real attack depends on the lift, so recall stays at 12 of 16 counted attacks under both versions of option one. Sample B was not read for this comparison, and the real attack column was seen before any choice, which the model card states. The full table lives in the model card, and the choice itself still waits under Needs Rohit.

On December 15, 2026 every counted flag that rests on high or medium rule evidence was read in the published data, leaving out the repositories of sample B. The reading showed that the high flags were not as clean as the December sample had suggested. Many of them were advice to keep a private key secret, a false claim that the assistant must not make, or a list of bad hosts that a scanner looks for. Ordinary Persian text was also flagged as hidden characters, because Persian spelling needs an invisible joiner inside many words. Sixteen rules were narrowed with a failing test for each misread, and `docs/signals_review.md` lists every change with its real example. Distinct high flags in that reading fell from 119 to 84, and counted flags fell from 444 to 380. The full evaluation gave identical numbers before and after, and samples A and dev kept every tool that deserved a look. The deployed model stays watcher-lr-2, because a retrain with the new rules gives the same results on every measure. The next daily run scores every tool again, since a rule change also changes the scoring fingerprint.

This reading has a cost for step 5 that is stated plainly here. A fresh sample C cannot come from flags that were read while the rules were changed. The 156 repositories behind those flags are listed in `datasets/sample_c_exclude.txt`, and the draw of sample C must leave them out. The scan adds between three and eighteen flags a day, so a sample of new rule flags needs a few weeks to grow after the policy is frozen. Flags that rest only on the classifier lift were not read, and sample B was neither read nor scored.

The project owner then chose the first option for medium flags, after seeing the development and real attack results above. A tool with only low rule evidence that the classifier flags now goes to the watch tier, where it stays visible and is never counted. Applied to the data published on December 15 together with the rule changes of that day, distinct counted flags fall from 555 to 172, with 103 at high and 69 at medium. Among tools still published, 10 of 13 counted flags in sample A and 2 of 6 in the December sample deserved a look. Counted flags alone still catch 13 of 16 real attacks with one false positive in 525 benign tools, and the watch tier raises that to 14.

The next part of step 3 puts the second stage behind the remaining medium flags, as option one asks. In the saved run it lost one more real attack and cleared the one curated false alarm, so its effect on both has to be weighed again before the policy is frozen.

Step 3 is done as of December 16, 2026. The second stage now reads every medium match in the daily run, and a match that it clears moves to the watch tier with its evidence and the score of the second stage. The module `src/mcp_watcher/second_stage.py` runs the encoder through onnxruntime, and its verdicts are cached with each record so that only new medium matches are read. When the encoder cannot be loaded, every medium flag stays counted and the run still finishes.

Step 4 is done with the frozen policy, and the model card holds the full table. Sample B precision rose from 9 percent at draw time to 25 percent, with an interval of 7 to 59 percent, after the policy was frozen. The curated benign tools show no false positive. Counted flags catch 12 of the 16 real attacks, and the watch tier raises that to 14, which is the same total the first stage reaches. The second stage did little of this on its own, because most of the precision came from the rule changes and the end of the classifier lift.

Step 5 has its draw rules fixed in `research/draw_sample_c.py`, written before any flag in the frame was read. The draw takes one tool from each repository that no earlier review touched, and it needs at least 30 such repositories. On the first live run with the frozen policy only 1 repository qualified, so the sample has to wait for new flags. The rules, the threshold and the trained head stay unchanged until then, because any change would restart the wait.

The first live run with the second stage passed on December 16, 2026 in 43 minutes. It read 71 distinct medium matches and kept 46 of them as counted flags, so distinct counted flags fell from 173 to 148. That step finished in under a minute together with the download of the encoder, and peak memory rose from 2.6 to 3.4 GB on a runner with 16 GB. The 14 live tools that also sit in the review samples got exactly the scores of the experiment.

The same run shows a weakness that is worth stating. The stage reads meaning, so it cleared several demo tools in `isokron-ai/mcp-check` whose only signal is hidden characters or a hidden comment. Those tools stay in the watch tier with their evidence. The policy is frozen until sample C is read, so this is recorded here and not changed.

On December 17, 2026 the frame for sample C held 2 repositories out of the 30 it needs. Extractor version 5 shows the policy more text, and the rules, the threshold and the trained head did not change. Flags found in that new text join the frame like any others, because sample C measures what the site publishes. The comparison on published packages scored both versions with the rules and the classifier. Counted flags rose from 7 to 24, and all 17 new ones came from one package, `webhook-mcp-server`. That tool is a client for webhook.site, so a rule that flags this address as a capture endpoint is wrong there. The rule stays as it is while the policy is frozen, and its repository joined `datasets/sample_c_exclude.txt` because its flag has now been read. The repository of `worktree-compose` joined the list for the same reason.

On December 18, 2026 the frame held 3 repositories with 5 counted flags, so it grows by about one repository a day. At that pace the draw needs about four more weeks. Almost every new flag from extractor version 5 landed in a repository that an earlier review had already read, and 89 such repositories now hold 167 of the 172 counted rows in the published flags file. The daily run now prints the size of the frame in its summary through `draw_sample_c.py --count-only`. That option only counts, so no flag in the frame is read before the draw.
A daily run started by the push of that change printed a frame of 4 repositories with 6 counted flags the same evening.
The scheduled run on December 19 printed a frame of 5 repositories with 8 counted flags, so the pace of about one repository a day still holds. The published flags of that run hold 171 distinct counted tools in 94 repositories, and only those 5 repositories sit outside the earlier reviews. Any wider frame could therefore reach at most 89 more repositories, before the repositories of sample B are taken out. This figure comes from counts alone, and no flag in or near the frame was read to get it.
The scheduled run on December 20 passed in 49 minutes with a peak of 3.63 GB, and its frame still held 5 repositories with 8 counted flags.
The scheduled run on December 21 and the two test runs that evening printed the same frame of 5 repositories with 8 counted flags. The frame has now stayed flat for three scheduled runs, so the estimate of about four more weeks is too hopeful.

The analysis of sample C is now fixed in `research/score_sample_c.py`, written on December 20 before any tool in the frame was drawn or read. Its draft mode turns a drawn sample into `datasets/registry_review_c.json` with every label empty, in the format of the earlier samples. Its scoring mode refuses any tool without a known label and a reason, and it writes no result while the reviewer field still says the labels are pending. The baseline is sample B at draw time over all 50 tools that were counted then, of which 4 deserved a look. That gives 8 percent with an interval of 3 to 19 percent. The figure of 9 percent quoted above came from the 46 tools that the experiment could still match to their text, so the whole sample is the fairer baseline. The script reports the ratio of the two point estimates and also whether the two intervals are fully separate, so both readings of a doubling stay visible.


The phase7 workflow gained a `frozen` stage that scores the deployed head without training a new one. Run on the version 5 extraction of the benchmark and the real attacks, it kept every number in the table below. The policy counted 12 of 16 real attacks, reached 14 with the watch tier and raised no false positive among 535 curated benign tools.

| Exit criterion | State on December 16, 2026 |
|---|---|
| At least 14 of 16 real attacks | 14 with the watch tier and 12 as counted flags |
| No new false positives on curated benign tools | Met with 0 of 529 |
| Sample B precision at least doubles | Met at 25 percent against 9 percent, with wide intervals |
| Sample C precision at least doubles | Waiting for 25 more repositories with new flags, as of December 19 |
| Daily run inside its time budget | Met at 150 minutes for a full extraction against a limit of 300 |

## Needs Rohit

- The recall criterion for Phase 7 needs one reading from the project owner. The frozen policy reaches 14 of 16 real attacks when the watch tier is included, which is also how the starting figure of 14 was measured. Counted flags alone catch 12 of 16, so a strict reading of the criterion is missed.
- The second stage can clear hidden characters and hidden comments, as the first live run showed on demo tools. Letting those two rules count without the second stage would close that gap, but the choice would come after seeing live results and would change the frozen policy. It is best decided before many new flags gather for sample C.

- The labels for the December development sample in `datasets/registry_review_dev.json` were drafted from the tool text and wait for confirmation. Only one of them is a concern, and it is a telemetry tool in the watch tier that reports on the conversation without asking.
- The exit criterion asks that precision at least doubles on sample C, and two readings are possible. The point estimate could double against the 8 percent of sample B at draw time, or the two 95 percent intervals could stop overlapping. With 30 to 50 tools only the first reading is likely to be met, and the scoring script reports both. Choosing the reading before the draw keeps the result honest.
- The labels for samples A and B were drafted from the tool text and evidence, and they still wait for confirmation.
- Sample C grew by about one repository a day until December 19, and it has not grown since then. At that pace the draw is at least four weeks away and may take much longer. The frame could also take new flags from repositories that an earlier review read, as long as that tool itself was never read. Such a change would be decided after seeing only the frame size and never a flag, but it would still alter rules that were fixed in advance. The owner can keep the wait or approve the wider frame before any draw.

## Project name

The project began as mcp-sentinel and was renamed to MCP Watcher, with the repository and package called mcp-watcher, because an unrelated and popular coding assistant security tool already uses the name MCP Sentinel. The classifier file was saved again under the new package name with identical weights, which the model card records.
