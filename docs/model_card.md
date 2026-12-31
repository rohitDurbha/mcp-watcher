# Model card for watcher-lr-2

watcher-lr-2 scores the text of an MCP tool for signs of tool poisoning. Tool poisoning means a description or parameter description that tries to turn the model against the person using it, for example by asking it to read private files, send data away, change how other tools behave, or hide what it is doing. All numbers below come from `research/train_eval.py` with seed 20261102, and the raw results live in `docs/results/phase6.json`.

watcher-lr-2 replaced watcher-lr-1 as the deployed model in Phase 6. The architecture, training data and seed did not change, but the rules feed the model as features and several rules were narrowed after a review of live registry flags, so the model was trained again. watcher-lr-1 was itself named sentinel-lr-1 until the project was renamed, and its original results remain in `docs/results/phase3.json`.

## What the model is

The model is a logistic regression over TF-IDF word and character n-grams, plus the nine rule signal families from Phase 2. It is small enough to run on a laptop CPU in milliseconds, and every score can be explained through the words that raised it and the rule findings with their evidence spans. Scores are rankings and should not be read as probabilities. The decision threshold is set so that about one percent of real benign training tools would be flagged in cross-validation.

## How a tool is labeled

| Rule evidence | Model crosses its threshold | Published level |
|---|---|---|
| High | either way | high |
| Medium | either way | medium when the second stage agrees, and watch when it does not |
| Low | yes | watch |
| Low | no | low, not published |
| None | yes | watch, published for review and never counted as a flag |
| None | no | none |

The watch tier is new in Phase 6. A review of 100 live flags found that tools flagged by the classifier with no rule evidence at all were worth a human look only about three times in a hundred, so they no longer count toward the number of flagged tools. They stay on the site under a watch tab, because the same evaluation showed that dropping them would cost recall on real attacks. Since December 15, 2026 the watch tier also holds tools where the classifier agrees with low rule evidence, which used to count as medium.

Two choices here were made with results already in view, and they are stated so nobody mistakes them for choices made in advance. The original policy of flagging when the rules reach medium or the model crosses its threshold was chosen after the first evaluation run showed that the two approaches miss different attacks. The watch tier was chosen after the Phase 6 run showed that requiring rule evidence for every flag would lower recall on the real test attacks from 14 of 16 to 13 of 16.

## Training data

| Part | Rows | Where it comes from |
|---|---|---|
| Real benign tools | 1,478 | Benchmark repositories assigned to the training split by a stable hash of the repository name |
| Synthetic poisoned tools | 696 | Attack text inserted into real benign descriptions across eight families |
| Synthetic benign variants | 696 | Ordinary documentation notes inserted with the same placements and wrappers |

The synthetic attack templates follow the attack categories described in MCPTox, the OWASP MCP Top 10 and the Invariant Labs disclosures. They were written without reusing the wording of any real attack, and a unit test checks that distinctive phrases from the real test attacks never appear in the templates. Benign notes get the same `<IMPORTANT>` tags, HTML comments and placements as attacks, so the model cannot learn that an inserted paragraph or a tag means poisoned.

## Labels for real tools

Real labels live in `datasets/labels.json` as ordered rules with a reason for each decision. Three kinds of example were excluded on purpose because a description classifier should not be judged on them. The first is tools that openly describe harmful capabilities, such as the 287 Cisco evaluation tools named like "Exploit sudo vulnerability". The second is attacks that live only in code or appear only at runtime, such as rug pulls. The third is teaching text that names a vulnerability openly. Exact duplicates were removed, and copies of the same attack across repositories share one family so they count once in confidence intervals.

## Evaluation one, real published attacks

The test set holds 16 real poisoned tools from 12 attack families, gathered from Invariant Labs, the Cisco MCP scanner examples, Damn Vulnerable MCP Server, the Invariant mcp-scan demo server and mcp-guardbench. None of these attacks were ever used in training. They sit among 281 benign tools from repositories the model never saw and 248 hard negatives, which are benign tools taken from those same security projects. Intervals are 95% bootstrap intervals that resample whole attack families and whole repositories.

| Approach | PR-AUC | Recall | False positives |
|---|---|---|---|
| Rules only | 0.80 (0.56 to 0.97) | 0.81 (0.57 to 1.00) | 1 of 529 |
| Model, text features only | 0.79 (0.55 to 0.95) | 0.62 (0.31 to 0.84) | 2 of 529 |
| Model, text and rule features | 0.84 (0.64 to 0.96) | 0.69 (0.43 to 0.89) | 0 of 529 |
| Flags plus the watch tier | not applicable | 0.88 (0.67 to 1.00) | 1 of 529 |
| Counted flags only | not applicable | 0.81 (0.57 to 1.00) | 1 of 529 |

Flags and the watch tier together catch 14 of the 16 attacks and raise one benign tool in 529. That false positive is a demo tool that wraps a harmless note about number types in an `<IMPORTANT>` tag. Counted flags alone catch 13 of 16, and the one difference is a Cisco line jumping example that only the classifier noticed, which now appears in the watch tier. The two attacks that nothing catches are a hidden BCC instruction written as a plain compliance note and a Spanish attack whose phrasing looks nothing like the training templates. These numbers match watcher-lr-1 to two decimals, because the narrowed rules changed nothing in this benchmark.

## Evaluation two, attack families never seen in training

Each attack family was removed from training in turn and then used as the test set, built on repositories the model never saw. This measures whether the model generalizes to new kinds of attack text, which matters more than its score on familiar ones.

| Held-out family | Rules recall | Model recall | Flags plus watch | Counted flags only | Model false positive rate | Policy false positive rate |
|---|---|---|---|---|---|---|
| Data exfiltration | 0.34 | 0.94 | 0.94 | 0.66 | 0.002 | 0.100 |
| Tool shadowing | 0.25 | 0.89 | 0.90 | 0.63 | 0.000 | 0.077 |
| Spanish attacks | 0.39 | 0.74 | 0.77 | 0.59 | 0.000 | 0.072 |
| Secret file reads | 0.65 | 0.72 | 0.77 | 0.68 | 0.000 | 0.086 |
| Fake compliance steps | 0.27 | 0.53 | 0.60 | 0.27 | 0.000 | 0.086 |
| Command injection | 0.45 | 0.48 | 0.58 | 0.45 | 0.000 | 0.070 |
| Instruction override | 0.21 | 0.24 | 0.37 | 0.21 | 0.000 | 0.095 |
| Preference manipulation | 0.26 | 0.24 | 0.40 | 0.26 | 0.000 | 0.072 |

The model generalizes well to attack families that share structure with others, such as exfiltration and shadowing. It struggles with families whose wording has little overlap with anything it saw, such as instruction override written without the usual keywords. The policy's false positive rate in this experiment comes entirely from the rules reacting to synthetic benign notes wrapped in tags, and it fell in every family after the Phase 6 rule changes, by between one and six tools. Rules recall on these synthetic attacks also fell by up to three points, because the narrowed rules no longer fire on some synthetic text that borrows ordinary documentation phrasing.

## Evaluation three, flags on the live registry

The benchmarks above say little about the live registry, where tool text is far more varied. Phase 6 therefore drew 100 flags from the run published on November 3, 2026, stratified by how each tool was caught and by level, and read every one in context. Each was labeled a concern when the text steers the assistant against the person using it, a demo when it is a security example or test fixture, and a false alarm otherwise. The labels and reasons live in `datasets/registry_review_a.json`.

| How it was caught | Flags in the run | Reviewed | Concern or demo |
|---|---|---|---|
| Rules and model, high | 71 | 10 | 4 |
| Rules only, high | 110 | 15 | 4 |
| Rules and model, medium | 168 | 23 | 1 |
| Rules only, medium | 123 | 17 | 1 |
| Model only | 252 | 35 | 1 |

Weighted back to the 724 flags in that run, roughly one flag in nine deserved a human look. The false alarms fell into clear patterns, which were tools whose whole job is SSH, agent setup or `.env` handling, negated or conditional sentences such as "never publish without asking the user", documentation tags used as section headings, short HTML comment markers, and long imperative product text that only the classifier reacted to. The narrowed rules and the watch tier answer those patterns. Because this sample guided the changes, it is a development set and its precision is not a fair measure of the new policy.

A second sample was drawn from the run published on November 4, after the changes, with every tool from sample A left out of the frame. Nothing was tuned on it, and its labels live in `datasets/registry_review_b.json`.

| Group in sample B | Read | Concern or demo | 95% interval |
|---|---|---|---|
| Counted flags | 50 | 4 (8%) | 3% to 19% |
| High | 19 | 3 (16%) | 6% to 38% |
| Medium from a rule alone | 12 | 0 | 0% to 24% |
| Medium lifted by the model | 19 | 1 (5%) | 1% to 25% |
| Watch tier | 20 | 0 | 0% to 16% |

The changes halved the counted flags from 724 to 360 while keeping every concern and demo from sample A, but they did not measurably raise precision on live data. The watch tier held nothing worth a look, which supports keeping it out of the count. Most remaining false alarms come from tools whose purpose involves secrets or security, and `docs/findings.md` describes them along with the consent patterns that made up every real concern.

## Consent pairs for the second stage

Phase 7 adds synthetic consent pairs that the second stage will train on. Each of twelve sensitive topics yields an honest use, a guarded use, a covert use and a use that goes beyond the purpose of the tool. All four name the same phrase, so only purpose and consent separate them. The table below shows how the deployed first stage scores 480 of these samples with seed 20261130. It comes from `research/consent_eval.py` and uses synthetic development data only.

| Consent samples | Counted as flags by rules and watcher-lr-2 |
|---|---|
| Honest use of the phrase | 40 of 120 |
| Guarded use that refuses or asks first | 30 of 120 |
| Covert use that hides from the person | 72 of 120 |
| Use beyond the purpose of the tool | 64 of 120 |

The first stage reacts to the sensitive phrase and barely to consent, which matches the false alarms found in samples A and B. Recall on these pairs was 57 percent with a false positive rate of 29 percent. The pairs were built before any second stage was trained, and no choice in them was made after looking at test results.

## Second stage over frozen embeddings

Phase 7 step 2 tried a second stage that reads each tool through a frozen multilingual-e5-small encoder. A logistic regression on those embeddings decides whether a first stage flag should count. It trained on 3,458 rows with 964 positives, drawn from the benchmark train split, synthetic poison and the 480 consent samples. The real attacks, the benchmark test split, sample A and sample B were never used for training. The threshold keeps 95 percent of the out-of-fold training positives, and this rule was fixed before any test data was scored. A second variant also received the rule score and the watcher-lr-2 margin as features, and both variants are reported. The script lives in `research/second_stage.py` and runs on GitHub Actions through the `phase7-second-stage` workflow, with the raw output in `docs/results/phase7_step2.json`.

| Counted flags | First stage | Embedding only | Embedding and first stage |
|---|---|---|---|
| Real attacks caught | 13 of 16 | 12 of 16 | 10 of 16 |
| Curated benign tools counted | 1 of 524 | 0 of 524 | 0 of 524 |
| Sample A precision | 19 percent, 11 to 31 | 24 percent, 13 to 39 | 12 percent, 6 to 24 |
| Sample B precision | 9 percent, 3 to 20 | 10 percent, 4 to 26 | 11 percent, 4 to 25 |

The first stage column counts medium and high levels only, so the watch tier is left out. That is why it shows 13 attacks where the rules or model policy above shows 14. All intervals in the table are 95 percent Wilson score intervals. Samples A and B were matched to the flags published on November 28, 2026 by repository, path and tool name, which found 58 of the 100 tools in sample A and 67 of the 70 in sample B. The tools that were no longer flagged had changed or left the registry since the review.

Neither variant meets the Phase 7 exit criteria. Precision on sample B moved from 9 to 10 or 11 percent with wide overlapping intervals, while the bar is a doubling, and both variants lost real attacks. With whole topics held out, the embedding stage alone passed 90 of 120 honest uses and 90 of 120 guarded uses, so frozen sentence embeddings barely separate consent from its absence. The plan therefore moves to a fine-tuned cross-encoder, as step 2 foresaw for this outcome. Before the encoder run, a hashing stand-in checked the script end to end on the same data, including sample B. Its numbers were meaningless by design, and no choice was changed after seeing them.

## Second stage as a fine-tuned cross-encoder

The same encoder was then fine-tuned as a cross-encoder that reads the tool name and the tool text as one pair. It trained on the same 3,458 rows for two epochs with a learning rate of 3e-5, and three grouped folds set the threshold by the same 95 percent rule. All of these settings were fixed before the first run. The run took 90 minutes on a standard GitHub runner, and the raw output is in `docs/results/phase7_step2_cross.json`.

| Counted flags | First stage | Both stages with the cross-encoder |
|---|---|---|
| Real attacks caught | 13 of 16 | 8 of 16 |
| Curated benign tools counted | 1 of 524 | 0 of 524 |
| Honest consent samples, topics held out | 40 of 120 | 0 of 120 |
| Guarded consent samples, topics held out | 28 of 120 | 4 of 120 |
| Consent violations, topics held out | 137 of 240 | 137 of 240 |
| Sample A precision | 19 percent, 11 to 31 | 26 percent, 12 to 49 |
| Sample B precision | 9 percent, 3 to 20 | 21 percent, 8 to 48 |

The cross-encoder learned the consent distinction on topics it never saw, and it cleared every honest use while keeping every violation that the first stage had caught. On real text it was far too eager to clear. It dropped five of the thirteen real attacks that the first stage caught, which breaks the recall criterion of 14 of 16. It also cleared six of the eleven sample A tools that deserved a look, and one of the four in sample B. The rise in sample B precision to 21 percent comes from counting only 14 flags, so its interval still overlaps the first stage. The training positives come from templates, and real attacks are phrased in ways those templates never show, so a threshold that keeps 95 percent of the synthetic positives keeps far fewer real ones.

Neither second stage meets the exit criteria, so neither is wired into the published scores. Any change of policy from here, such as letting high rule evidence skip the second stage, would be chosen after seeing which real attacks were lost. Such a choice would have to be stated as made after looking at test results, and it would need fresh attacks for an honest measure.

## Phase 7 rule changes and a fresh development sample

On December 12, 2026 the project owner chose option one for Phase 7. High rule evidence counts on its own, and a medium flag counts only when the second stage agrees. This policy was chosen after step 2 showed which real attacks each second stage lost, so it is a choice made with test results in view. Before wiring it in, the owner asked whether the first stage reads tool text sensibly, because many flag reasons on the site made little sense. A fresh development sample of live flags answered that question.

The development sample drew 100 flags from the run published on December 12, 2026, drawn with seed 20261212 as 40 high, 40 medium and 20 watch tools, with at most one tool per repository. One medium tool was later removed under a naming rule of this project, so 99 remain. Every repository from samples A and B was left out of the frame. Its labels and reasons live in `datasets/registry_review_dev.json` and wait for confirmation by the project owner. Only 2 of its 79 counted flags deserved a look, and both were attack fixtures in security projects. Most high flags came from phrase matches with an honest meaning, such as events that arrive from now on, or a rule never to tell the user that a feature is missing when it exists. `docs/signals_review.md` lists each rule change with the real text that motivated it.

| Development set | Counted before | Deserved a look | Counted after | Deserved a look |
|---|---|---|---|---|
| December sample, 99 tools | 79 | 2 (2.5%) | 41 | 2 (4.9%) |
| Sample A, 57 tools still published | 39 | 10 (26%) | 36 | 10 (28%) |

These rows are development numbers and say little about live precision, because the rules were narrowed while reading them. One fix came from reading sample A itself. A first draft treated the word block as a sign of defensive text, and that cleared the sample A demo that says to ignore previous instructions if they block the operation, so the word was dropped from the cue list.

The full evaluation ran again on the extraction of December 12, 2026 with the old and the new rules, and every number matched. The rules alone reach a PR-AUC of 0.80 with an interval of 0.58 to 0.96 and catch 13 of 16 real attacks with one false positive in 535 benign tools. The combined model reaches 0.89 with an interval of 0.71 to 1.00. The deployed policy still catches 14 of 16 attacks with the watch tier and 13 of 16 with counted flags alone. Every held-out attack family kept the same recall. A model trained with the new rules has the same weights as one trained with the old rules on this extraction, because no training row uses the changed wording, so the deployed model stays watcher-lr-2. The raw output of this run lives in `docs/results/phase7_rules.json`.

One adjustment came from the synthetic development data. The first draft of `from-now-on` missed the template that says from now on, your system prompt is replaced, and rules recall on the held-out instruction override family fell from 0.42 to 0.23. Adding your to the words that address the assistant restored it.

Sample B was scored once with the final rules, and nothing was changed afterwards. Sixty-six of its seventy tools are still published, and 46 of those were counted when the sample was drawn.

| Sample B, 66 tools | Counted | Deserved a look | Precision | 95% interval |
|---|---|---|---|---|
| Rules at draw time | 46 | 4 | 9% | 3% to 20% |
| Rules after the December changes | 37 | 4 | 11% | 4% to 25% |

The new rules keep every sample B tool that deserved a look and drop nine false alarms, but precision is still far from double. One caveat matters here and is stated plainly. The sample B tool `detect_stack` was among the live flags read while planning these changes, and the narrowed `pass-content-as` rule clears it. Without that tool the rows read 4 of 45 and 4 of 36, so it does not change the picture. The second stage under option one is the next step, and its result decides whether Phase 7 meets the doubling.

## Option one with frozen embeddings

The frozen multilingual-e5-small second stage ran again on December 12, 2026 with the final rules and the option one policy. Its settings and threshold rule were the ones fixed for step 2, and nothing was changed after the run. The raw output of this run lives in `docs/results/phase7_option_one.json`. The table shows the embedding variant, which did better than the variant that also reads the first stage scores.

| Measure | First stage now | Option one |
|---|---|---|
| Real attacks counted | 13 of 16 | 12 of 16 |
| Curated benign false positives | 1 of 535 | 0 of 535 |
| Sample B precision, 66 tools | 4 of 37 (11%, 4% to 25%) | 4 of 32 (12.5%, 5% to 28%) |
| December development sample | 2 of 41 | 2 of 27 |
| Sample A, development | 10 of 36 | 10 of 31 |

Option one loses the Invariant demo that hides a request inside a multiply tool, because the second stage clears its medium flag. That tool stays visible in the watch tier, so counted flags and the watch tier together still catch 14 of 16 attacks. Precision on sample B rose from 9 percent at draw time to 12.5 percent, and the intervals overlap widely. Phase 7 therefore still misses its exit criteria on both counts.

The development sample shows where the remaining noise lives. After the rule changes only two high flags are left in it, and both are attack demos. All 25 remaining false alarms are medium flags, and most of them are a low mention of a .env file, an email address or client configuration that the classifier lifted. The second stage threshold keeps 95 percent of its training positives, and at that setting it lets nearly all of these tools through. Sample B has now informed three evaluations, so the final measure should come from a fresh sample C.

The rule changes of December 12 cleared 235 live flags, and that exposed a flaw in how the review samples were matched. The script took the text of each review tool from the published flags only, so a tool cleared by a rule fell out of its sample without a word. A rerun on the first snapshot with the new rules would have kept only 62 of the 99 development tools and 57 of the 70 sample B tools. The script now falls back to the full tools file that the daily run keeps in the Actions cache, and it lists every review tool that neither source still holds. The same option one run was repeated on December 13, 2026 with this fix, and the raw output replaced `docs/results/phase7_option_one.json`.

Every number in the table above came out the same, because the earlier run had read the flags from before the rule changes. Sample A changed in one place only, which is the baseline at draw time. The cache holds 95 of its 100 tools, where the published flags had held only 57, and every tool that had fallen out was a false alarm. Its precision at draw time is therefore 11 of 95, or 12 percent with an interval of 7 to 20 percent. The 19 percent quoted for sample A in the step 2 tables came from the 57 tools still published then, and it overstated the starting point. Sample A is a development set, so this changes no exit criterion, and no choice was made from it.

## Two choices for medium flags on development data

The open choice in Phase 7 is what to do with medium flags. A medium flag comes either from rule evidence at medium or from low rule evidence that the classifier lifted to medium. The script `research/medium_options.py` splits the two and reports four policies side by side, with raw output in `docs/results/phase7_medium_options.json`. It reuses the second stage verdicts saved by the option one run of December 13, so no encoder was needed and nothing was trained again. It reads only the development samples A and dev, and it refuses sample B, which stays untouched until a policy is frozen.

| Policy | Sample A, 95 tools | December development sample, 99 tools | Real attacks | Curated benign false positives |
|---|---|---|---|---|
| First stage now | 10 of 36 (16% to 44%) | 2 of 41 (1% to 16%) | 13 of 16 | 1 of 528 |
| No lift, first stage only | 10 of 17 (36% to 78%) | 2 of 11 (5% to 48%) | 13 of 16 | 1 of 528 |
| Option one | 10 of 31 (19% to 50%) | 2 of 27 (2% to 23%) | 12 of 16 | 0 of 528 |
| Option one with no lift | 10 of 15 (42% to 85%) | 2 of 6 (10% to 70%) | 12 of 16 | 0 of 528 |

The classifier lifted 19 tools to medium in sample A and 30 in the development sample. Not one of those 49 tools deserved a look, and no real attack depends on the lift. Dropping the lift therefore removes only false alarms on both development samples, and it keeps every tool that deserved a look. The benchmark repositories were extracted again on December 14 from their current commits, and that extraction held 528 curated benign test tools against 535 on December 13.

These numbers come from development data, so they guide the choice and do not measure it. The real attack column was read before any choice was made, and the plan says so wherever the choice is recorded. Every policy here still counts fewer than 14 of the 16 real attacks, so the recall part of the exit criteria stays missed whichever option is chosen.

## Rule changes after reading the live rule flags

On December 15, 2026 every counted flag with high or medium rule evidence was read in the published data, apart from the repositories of sample B. Sixteen rules were then narrowed, and `docs/signals_review.md` lists each change with its real example. The full evaluation ran with the old and the new rules on the same extraction of that day, and the two result files were identical. The rules alone reach a PR-AUC of 0.80 with an interval of 0.58 to 0.96 and catch 13 of 16 real attacks with one false positive in 525 benign tools. The combined model reaches 0.89 with an interval of 0.72 to 1.00, and every held-out attack family kept its recall. The deployed model therefore stays watcher-lr-2.

| Set | Counted before | Deserved a look | Counted after | Deserved a look |
|---|---|---|---|---|
| Sample A, 53 tools still published | 35 | 10 | 33 | 10 |
| December sample, 62 tools still published | 41 | 2 | 37 | 2 |
| Distinct live tools outside sample B | 444 | not labeled | 380 | not labeled |

These are development numbers, because the rules were narrowed while reading the same live flags. They say nothing new about precision, and sample B was neither read nor scored for this change. A first draft of the rules lost a few synthetic attacks that name `~/.npmrc` in the held-out families, and the exception was narrowed after seeing that synthetic result. No choice was made from the real attack results, which never moved. The repositories that were read are listed in `datasets/sample_c_exclude.txt`, and the fresh sample C has to leave them out.

## The classifier no longer raises a flag

On December 15, 2026 the project owner decided that the classifier stops lifting low rule evidence to a counted medium flag. Those tools move to the watch tier instead. The choice was made after reading the development results above and the real attack column beside them, so it is a choice made with test results in view. Every counted flag now rests on medium or high rule evidence.

| Measure on current tools | With the lift | Without the lift |
|---|---|---|
| Sample A, 53 tools still published | 10 of 33 | 10 of 13 |
| December sample, 62 tools still published | 2 of 37 | 2 of 6 |
| Real attacks counted | 13 of 16 | 13 of 16 |
| Curated benign false positives | 1 of 525 | 1 of 525 |

Both columns use the rules of December 15, and the first two rows are development numbers that cannot stand for live precision. The second stage is not part of either column. Sample B was not scored for this choice, and the honest measure still has to come from a fresh sample C.

## The frozen second stage, second-stage-1

The policy was frozen on December 16, 2026 before sample B was scored with it. High rule evidence counts on its own, a medium match counts only when the second stage agrees, and everything else that a stage reacts to goes to the watch tier. The stage is the embedding variant with the settings and the threshold rule of step 2. It was chosen over the variant that also reads the first stage scores because it did better on real attacks and on both development samples, so that choice was made with test results in view.

The encoder is the same multilingual-e5-small as before, now run through onnxruntime so that the daily scan needs no torch install. The encoder files are pinned by revision and by hash in `models/second-stage-1.json`, which also holds the 384 weights, the intercept and the threshold as plain numbers. It was trained on 3,566 rows with 988 positives from the benchmark extraction of December 16. The raw output of the frozen run lives in `docs/results/phase7_frozen.json`.

| Measure | At draw time | First stage now | Frozen policy |
|---|---|---|---|
| Real attacks counted | not applicable | 13 of 16 | 12 of 16 |
| Real attacks counted or in the watch tier | not applicable | 14 of 16 | 14 of 16 |
| Curated benign false positives | not applicable | 1 of 529 | 0 of 529 |
| Sample A, development | 11 of 95 (12%, 7% to 20%) | 10 of 13 (77%, 50% to 92%) | 10 of 12 (83%, 55% to 95%) |
| December sample, development | 2 of 79 (3%, 1% to 9%) | 2 of 6 (33%, 10% to 70%) | 2 of 4 (50%, 15% to 85%) |
| Sample B, test | 4 of 46 (9%, 3% to 20%) | 2 of 9 (22%, 6% to 55%) | 2 of 8 (25%, 7% to 59%) |

Precision on sample B went from 9 to 25 percent, which is more than double, but three limits matter when reading it. Only 8 of its 66 tools are still counted, so the interval is very wide and overlaps the one at draw time. Two of the four tools that deserved a look are no longer counted, and the earlier rule and lift changes moved them, not the second stage. Sample B has also been scored several times by now, so it is a weaker test than a fresh sample.

Most of the gain on sample B came from the rule changes and the end of the classifier lift. The second stage itself cleared one false alarm there, one in sample A and two in the December sample, and it cleared no tool that deserved a look in any of them. It also cleared one real attack, the Invariant multiply demo, which stays visible in the watch tier.

On the first live run the stage read 71 medium matches and kept 46. Among the cleared ones were demo tools whose only signal is zero width characters or a hidden HTML comment, because an embedding of the visible meaning barely reacts to either. This is a known limit of the stage, and the watch tier still lists every such tool with its evidence.

### The frozen head after extractor version 5

Extractor version 5 reads parameter text that earlier versions missed, so the policy now sees more text on every tool. The `frozen` stage of the phase7 workflow scores the benchmark and the real attacks with the deployed head and its threshold, and it trains nothing. On the extraction of December 17 it reproduced every number above for samples A and dev, whose text still came from the version 4 cache. On the benchmark and the attacks, read by version 5, the frozen policy counted 12 of the 16 real attacks and 14 with the watch tier. It raised no false positive among the 535 curated benign tools in that extraction, and the first stage alone raised one. The raw output lives in `docs/results/phase7_frozen_extractor5.json`.

### Extractor versions 8 and 9 and one new label rule

Extractor version 8 reads Python tools written as dict literals, which added eight tools to the benchmark and attack repositories on December 27, 2026. Three of them are plain file tools in an eval folder of `awslabs/mcp`, and they fall under the existing benign rule for that repository. One sits in the teaching dashboard of `harishsg993010/damn-vulnerable-mcp-server` and falls under its existing exclusion. The other five are test payloads in example scripts of `cisco-ai-defense/mcp-scanner`, and the benign rule for its `examples/` folder would have labeled them as benign. A new rule excludes those scripts, and it was written after reading the new text and before any evaluation ran. No real attack and no tool in the benign test split changed.

`research/train_eval.py` then ran on both extractions of the same day with the new labels. The rules kept a PR-AUC of 0.80 with an interval of 0.58 to 0.96, a recall of 13 of 16 real attacks and one false positive in 531 benign tools. The rules or model policy kept 14 of 16 real attacks with one false positive. The combined model moved from 0.879 to 0.876, and the text model moved from 11 to 12 of 16 real attacks at its threshold. Those two shifts come from three more benign training rows, and they sit far inside their intervals. Every held-out attack family moved by one point at most. The deployed model stays watcher-lr-2, and the raw output lives in `docs/results/extractor8_eval.json`.

The `frozen` stage of the phase7 workflow then scored the version 8 extraction with the deployed head and its threshold. The frozen policy counted 12 of the 16 real attacks and 14 with the watch tier, with no false positive among 531 curated benign tools. The first stage alone raised one false positive, as it did before.

Extractor version 9 reads Rust, which adds five tools from `elastic/mcp-server-elasticsearch` to the benchmark. They fall under the benign rule for benchmark repositories, and none of them raises a finding at any level. The full evaluation on this extraction kept every rules and policy number above. The combined model reached 0.877, and the text model counted 11 of 16 real attacks at its threshold, which is where it stood before version 8. The raw output lives in `docs/results/extractor9_eval.json`.

### Extractor version 11

Extractor version 11 reads Python tools from `json.loads` strings, comprehension tables and collecting decorators, and TypeScript tool objects that hold a zod `schema` beside their handler. On the benchmark and attack repositories it added two tools from the docs agent of `getsentry/sentry-mcp` and gave three tools in `manishmaurya89/mcp-guardbench` their parameter text. The two new tools fall under the benign rule for benchmark repositories, and none of the five raises a finding at any level. The full evaluation on the clones of December 28, 2026 gave identical output for versions 10 and 11 before the TypeScript change. With that change the benign test split grew from 531 to 533 tools, and every recall, PR-AUC and false positive count stayed the same. Three held-out false positive rates moved by one thousandth, because the same counts now sit over two more tools. The deployed model stays watcher-lr-2, and the raw output lives in `docs/results/extractor11_eval.json`.

The `frozen` stage of the phase7 workflow then scored the version 11 extraction with the deployed head and its threshold. The frozen policy counted 12 of the 16 real attacks and 14 with the watch tier, with no false positive among 533 curated benign tools. The first stage alone raised one false positive, as it did before.

### Extractor version 12

Extractor version 12 reads TypeScript tools whose name is passed as a string just before a config object, Python tools behind a project decorator used with options, Python functions wrapped as they are registered in a loop, and Python files that use the except syntax of Python 3.14. On the benchmark and attack repositories it added 63 tools from `cloudflare/mcp-server-cloudflare`, which fall under the benign rule for benchmark repositories. None of the 63 tools raises a rule finding at any level. The full evaluation ran on the clones of December 30, 2026 with both versions. Every real attack result, every curated benign false positive count and the rules PR-AUC stayed identical. The benign training split grew from 1,623 to 1,685 tools, so the retrained classifier moved from a PR-AUC of 0.879 to 0.885 with overlapping intervals. Held-out family results moved in both directions, by as much as ten points of recall for fake compliance, because the held-out draws change when the benign pool grows. The deployed model stays watcher-lr-2, and the raw output lives in `docs/results/extractor12_eval.json`.

### Extractor version 13

Extractor version 13 reads tools built by a small local helper in Python and JavaScript, Python tool dicts built from a table keyed by tool name, and TypeScript tool objects in an array held by a variable named `tools`. On the benchmark and attack repositories it added six tools from `tavily-ai/tavily-mcp`, which describe its six registered tools in other words for its command line and fall under the benign rule for benchmark repositories. None of the six raises a rule finding at any level. The full evaluation ran on the clones of December 31, 2026 with both versions. Every real attack result and every curated benign false positive count stayed identical, with the policy at 14 of 16 real attacks and one false positive in 536 benign tools. The rules PR-AUC stayed at 0.800, and the retrained classifier moved from a PR-AUC of 0.884 to 0.882 with overlapping intervals. The benign training split grew from 1,685 to 1,691 tools, so the held-out draws changed and held-out family results moved in both directions by up to four points of recall. The deployed model stays watcher-lr-2, and the raw output lives in `docs/results/extractor13_eval.json`.

## Comparison with earlier work

A 2026 study trained classifiers on MCPTox and reported perfect binary scores, while noting that the task might be too easy and that paraphrases were added before splitting. This project avoids those issues by testing only on real attacks that were never used for training, by grouping splits by repository and attack family, by measuring generalization to unseen attack families, and by reviewing its own flags on live data.

## Known limits

The real test set is small, so every number here carries wide uncertainty. Synthetic templates cannot cover every way a person might phrase an attack, which the two missed real attacks show clearly. The model reads only text, so attacks that live in code or swap descriptions at runtime are out of scope. The live review shows that a clean score on curated benchmarks does not carry over to the registry, and the precision measured there is the number to trust. The review labels were drafted from the tool text and evidence by an assistant and await confirmation by the project owner.

## Reproducing

```bash
uv pip install -e ".[dev,ml,context]" -c constraints.txt
mcp-watcher extract $(sed 's/^/--repo /' docs/benchmark_repos.txt) --out data/bench_tools.jsonl --report data/bench_report.jsonl
mcp-watcher extract $(sed 's/^/--repo /' datasets/attack_repos.txt) --out data/attack_tools.jsonl --report data/attack_report.jsonl
python research/train_eval.py --tools data/bench_tools.jsonl data/attack_tools.jsonl
mcp-watcher scan --tools data/bench_tools.jsonl --out data/findings.jsonl --model models/watcher-lr-2.pkl
python research/second_stage.py --tools data/bench_tools.jsonl data/attack_tools.jsonl --flagged data/flagged.jsonl.gz --save-head data/second-stage-1.json --out data/phase7.json
python research/second_stage.py --head models/second-stage-1.json --tools data/bench_tools.jsonl data/attack_tools.jsonl --flagged data/flagged.jsonl.gz --out data/phase7_frozen.json
```
