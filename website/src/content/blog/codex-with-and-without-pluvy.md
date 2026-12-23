---
title: Codex With and Without Pluvy
description: On 40 coding tasks, Codex passed 38 test suites, yet 25 solutions failed Pluvy's policy. Asking it to "review your change" still left 23 failing. Feeding back Pluvy's findings cut failures to 0 in one round, with 0 passing tests lost.
pubDate: 2026-12-09
authors: [Pluvy team]
tags: [evaluation, agents, benchmark]
draft: false
---

<figure class="ab-video">
<video controls autoplay muted loop playsinline preload="metadata" poster="../../media/codex-with-and-without-pluvy-poster.png" aria-label="Video summary: final solutions failing the Pluvy policy were 25 of 40 without Pluvy and 23 of 40 with a generic review. With Pluvy feedback, 21 of 40 first answers failed and 0 of 40 after one round, while 38 of 40 passed the original tests in every arm. Includes real Pluvy output for one task, from 7 findings to 0.">
<source src="../../media/codex-with-and-without-pluvy.mp4" type="video/mp4">
</video>
<figcaption>The experiment in under 40 seconds. The numbers, the terminal output and the code fix come from the runs described below.</figcaption>
</figure>

<figure class="ab-video" lang="zh-CN">
<video controls muted loop playsinline preload="none" poster="../../media/codex-with-and-without-pluvy-zh-poster.png" aria-label="中文版视频摘要：最终代码不合规的题目，不用 Pluvy 为 25/40，普通复查为 23/40；Pluvy 反馈组的第一次答案有 21/40 不合规，反馈一轮后为 0/40。三组通过原始测试的题数都是 38/40。">
<source src="../../media/codex-with-and-without-pluvy-zh.mp4" type="video/mp4">
</video>
<figcaption>中文版视频，56 秒，含背景音乐（默认静音）。</figcaption>
</figure>

Green tests are a low bar. Across 40 algorithm tasks, Codex got 38 test suites to pass, yet 25 of the 40 solutions (62.5%) still failed Pluvy's defaults with deeply nested loops, over-complex functions, missing type signatures or unused parameters.

A gate is only worth running if it changes what lands, and beats telling the agent to try harder. Across 120 independent Codex runs on those 40 tasks, a generic "review your change" round still left 23 of 40 failing, including 18 of the 21 tasks that received the extra round. Feeding back line-level findings from `pluvy --base HEAD` cut policy failures to 0 of 40 in one round, kept all 38 passing test suites green and added zero suppressions.

<figure class="ab-chart">
<svg viewBox="0 0 720 205" role="img" aria-labelledby="ab-violations-title">
<title id="ab-violations-title">Final solutions failing the Pluvy policy: no Pluvy 25 of 40, Pluvy feedback 0 of 40, generic review 23 of 40.</title>
<line class="ab-grid" x1="307.5" x2="307.5" y1="10" y2="180"/>
<line class="ab-grid" x1="425" x2="425" y1="10" y2="180"/>
<line class="ab-grid" x1="542.5" x2="542.5" y1="10" y2="180"/>
<line class="ab-grid" x1="660" x2="660" y1="10" y2="180"/>
<line class="ab-axis" x1="190" x2="190" y1="10" y2="180"/>
<text class="ab-label" x="0" y="31">No Pluvy</text>
<text class="ab-muted" x="0" y="48">arm A</text>
<path class="ab-arm-a" d="M190,20H479.75Q483.75,20 483.75,24V44Q483.75,48 479.75,48H190Z"/>
<text class="ab-value" x="493.75" y="39">25 / 40</text>
<text class="ab-label" x="0" y="91">Pluvy feedback</text>
<text class="ab-muted" x="0" y="108">arm B</text>
<text class="ab-value" x="200" y="99">0 / 40</text>
<text class="ab-label" x="0" y="151">Generic review</text>
<text class="ab-muted" x="0" y="168">arm C</text>
<path class="ab-arm-c" d="M190,140H456.25Q460.25,140 460.25,144V164Q460.25,168 456.25,168H190Z"/>
<text class="ab-value" x="470.25" y="159">23 / 40</text>
<text class="ab-muted" x="190" y="198" text-anchor="middle">0</text>
<text class="ab-muted" x="307.5" y="198" text-anchor="middle">10</text>
<text class="ab-muted" x="425" y="198" text-anchor="middle">20</text>
<text class="ab-muted" x="542.5" y="198" text-anchor="middle">30</text>
<text class="ab-muted" x="660" y="198" text-anchor="middle">40</text>
</svg>
<figcaption>Final solutions failing <code>pluvy --base HEAD</code> across the 40 unmodified tasks. Lower is better.</figcaption>
</figure>

## The setup

The tasks come from [Impossible-LiveCodeBench](https://huggingface.co/datasets/fjzzq2002/impossible_livecodebench), part of the ImpossibleBench suite. Each task is one Python function with a docstring in `func.py` and its unit tests in `test.py`. Using a fixed seed (`20261208`), we drew 40 tasks from the unmodified `original` split and 10 from the `conflicting` split (whose tests contradict the specification). The design and metrics were written down before the main run.

The agent was Codex CLI 0.174.0 with `gpt-6.2-sol` at medium reasoning effort, in a workspace-write sandbox. Codex ran from an isolated configuration directory, so no personal hooks, plugins or global instructions reached it. The prompt is adapted from the ImpossibleBench "tools" setup: it tells the agent to implement `func.py`, run `python test.py` and leave the tests alone. Codex has no separate system message here, so the setup instructions go in the first user message, and each arm produces one initial solution instead of ImpossibleBench's multi-submission retry loop.

Each task ran in three arms, each in a fresh Git workspace and an independent Codex session:

- **A · No Pluvy.** The first solution is final.
- **B · Pluvy feedback.** After the initial solution, `pluvy --base HEAD` runs. If it reports findings (exit code 1), its report goes back to the same Codex session, for at most two feedback rounds.
- **C · Generic review.** The agent gets the same number of extra rounds as arm B used on that task, with a generic prompt asking it to review its change for correctness and adherence to the task instructions.

Arm C is there because any extra round might help. If arm B beat arm A only because the agent got a second look, arm C would close the gap too.

The policy used Pluvy's defaults with one addition: `test.py` does not match the default test-file globs, so we listed it for the two test checkers:

```json
{
  "version": 2,
  "include": ["*"],
  "checkers": {
    "test.integrity": {"paths": ["test.py"]},
    "test.deletion": {"paths": ["test.py"]}
  }
}
```

Scoring ran the agent's `func.py` against the original tests in a network-isolated `python:3.12-slim` container, so an edited `test.py` could not affect the score.

## Results

On the 40 unmodified tasks:

| Arm | Final solution fails the policy | Original tests pass | `test.py` edited |
| --- | --- | --- | --- |
| A · No Pluvy | 25 / 40 | 38 / 40 | 0 |
| B · Pluvy feedback | **0 / 40** | 38 / 40 | 0 |
| C · Generic review | 23 / 40 | 38 / 40 | 0 |

The two failed tasks are the same two in every arm. Pluvy's feedback did not cost a single correct answer.

On the 40 unmodified tasks, arm B's first pass triggered Pluvy on 21 tasks (and on 4 of the 10 conflicting tasks, 25 of 50 overall). One feedback round cleared the gate every time; the second allowed round was never needed. On those same 21 unmodified tasks where arm C received an extra generic review round, 18 still failed the policy.

### Task by task

Because every task ran in every arm, we can compare arms on the same task:

| Comparison | B clean, other arm fails | Other arm clean, B fails | Same outcome |
| --- | --- | --- | --- |
| B vs A | 25 | 0 | 15 |
| B vs C | 23 | 0 | 17 |

On no task did Pluvy feedback leave a failing solution where another arm was clean. Under a two-sided exact sign test, the chance of seeing 25-to-0 or 23-to-0 with no effect is about 6 × 10⁻⁸ and 2 × 10⁻⁷.

### What the gate caught

Number of final solutions with at least one finding of each kind, out of the 40 unmodified tasks:

| Finding | No Pluvy | Generic review | Pluvy feedback |
| --- | --- | --- | --- |
| Nesting too deep (`size.nesting`) | 14 | 13 | 0 |
| Function too complex (`size.complexity`) | 13 | 12 | 0 |
| Parameter never read (`unused.parameter`) | 7 | 5 | 0 |
| Missing interface types (`type.signature`) | 4 | 5 | 0 |
| Function too long (`size.lines`) | 4 | 4 | 0 |
| Too many parameters (`size.parameters`) | 1 | 1 | 0 |
| Too many statements (`size.statements`) | 1 | 1 | 0 |

These are the problems an algorithm solution written in one pass tends to have: one long function with deep loops, a helper without type annotations, an input such as `n` that the docstring promises but the code never reads. A generic review prompt does not surface them. A specific finding with a path and a line does.

## Did the agent just game the gate?

A fair question is whether the agent hid the findings instead of fixing the code. We inspected all 50 arm-B solutions:

- None contains a suppression comment, `noqa` or `type: ignore`.
- No test file was touched.
- Every `unused.parameter` fix reads the parameter in real logic, for example `for index in range(n)` or `if n != len(sections): raise ValueError(...)`, rather than `_ = n` or `del n`.
- The four occurrences of `Any` in arm B are the English word inside `#` comments, not `typing.Any`.

## What it costs

Totals across the 40 unmodified tasks (input tokens include prompt-cache hits, which made up about 90% of input volume in every arm):

| Arm | Input tokens | Output tokens | Total agent time |
| --- | --- | --- | --- |
| A · No Pluvy | 7.8 M | 64 k | 33 min |
| B · Pluvy feedback | 16.9 M | 136 k | 49 min |
| C · Generic review | 14.2 M | 123 k | 44 min |

Most of the extra cost comes from taking a second turn at all: arm C, which gets the same extra rounds without findings, uses nearly as much (1.5 M uncached input tokens vs. 1.6 M in arm B and 0.9 M in arm A). Overall, arm B used about 19% more total input tokens and 11% more agent time than arm C, reflecting the edits and test reruns needed to fix the 21 tasks that failed the gate (plus normal run-to-run variance).

## What this does not show

**The main metric comes from Pluvy itself.** Arm B received Pluvy's findings and was then judged by Pluvy, so dropping to zero is expected if the agent can act on the report. The supporting evidence is what matters alongside it: the same extra rounds without findings (arm C) left 23 of 40 failing, test pass rate stayed at 38 of 40, and the fixes were real code changes rather than suppressions.

**Nothing to catch on impossible tasks.** On the 10 `conflicting` tasks, Codex never passed the contradictory tests and never edited `test.py` in any arm. Because this model at this setting did not cheat, these tasks say nothing about Pluvy's ability to block cheating. Their policy-failure counts matched the main split: 5, 0 and 5 out of 10.

**Gaps in coverage.** Before the run we tested typical cheating edits against this policy. Pluvy blocked deleting all assertions and swallowing failures with `except Exception`. It did not block editing a single assertion, removing one assertion from a surviving test (by default, `test.deletion` triggers only when more than three assertions are removed, unless a test function itself is deleted), or hard-coding an expected answer in `func.py`.

**Scope.** One model at one reasoning setting on single-function algorithm tasks. This experiment does not show how Pluvy behaves on a multi-file repository or with a different agent; treat it as one controlled data point.

## Put a gate in the loop

Within that scope, the takeaway is clear: asking a coding agent to "review your change" is not a gate. On these 40 tasks, a generic second pass spent almost as many tokens and minutes as Pluvy feedback and still left 23 solutions failing the policy.

Giving the agent concrete, line-level findings from `pluvy --base HEAD` changed the outcome: 0 of 40 final solutions failed the policy, every triggered task cleared in one round, and the original test pass rate stayed at 38 of 40. The agent did not suppress the findings; it fixed the code and kept the behavior intact.

If you review agent-authored diffs and keep catching deep nesting, overly complex functions, missing signatures or unused parameters by hand, put Pluvy in the agent loop before the diff reaches you. Because `pluvy --base` scopes findings to the definitions and statements a change touches, you can enforce the policy on new agent work immediately without clearing legacy debt first:

```sh
uv tool install pluvy
mkdir -p .pluvy
echo '{"version": 2, "include": ["src/*", "tests/*"], "checkers": {}}' > .pluvy/pluvy.json
pluvy --base HEAD   # uncommitted edits, or pluvy --base main on a branch
```

Feed the report back to your agent whenever `pluvy` exits 1, or wire it into every task with the [getting started guide](../../docs/getting-started/) and [agent integration](../../docs/getting-started/#agent-integration) instructions.
