# Prove completion first, then cut calls

**Executive answer.** Keep the current single flat loop: one model looks at the screen, picks an action, acts and looks again. Rebuild what surrounds it as a **guarded, accessibility-first loop**. Code proves whether a task is finished, a policy gate stops dangerous actions, and one model call may return several actions that are each re-checked before they run. Do three things first. **(1)** Land the pending bug fixes and build a resettable benchmark whose success checks read real Windows state. **(2)** Add approval for irreversible actions, an app allow-list and screenshot redaction. **(3)** Choose and switch to a successor for gpt-4.1-mini by early April 2027. Batching follows. This order matters because "done" is currently the agent's own claim, so no speed or model change can yet be shown to help. With this part-allocated team, expect a minimum version around the end of April 2027 and the full design around late September at the earliest (estimates).

## gpt-4.1-mini stops working on 14 April 2027

Azure already lists gpt-4.1-mini as deprecated, with **retirement on 2027-04-14**. The named replacement is gpt-6-luna for Global and Data Zone deployments, or gpt-5-mini for Regional ones ([Microsoft schedule](https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/model-retirement-schedule)). Retired models return an error, and the date cannot be extended ([lifecycle policy](https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/model-retirements)).

Test these on the project's own tasks:

| Candidate | Why | Watch for |
|---|---|---|
| **gpt-6-luna**, reasoning `none` and `low` | Microsoft's replacement; $0.10 in / $0.50 out per million tokens, against $0.40 / $1.60 today ([Azure prices](https://prices.azure.com/api/retail/prices?$filter=armRegionName%20eq%20'eastus2'%20and%20contains(meterName,'luna'))) | Defaults to `medium` reasoning ([guide](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/reasoning)) |
| **claude-haiku-5-5**, thinking disabled | Same price; its vendor reports 72.4% against Luna's 48.9% on a desktop benchmark subset ([Anthropic](https://www.anthropic.com/news/claude-haiku-5-5)) | Vendor claim; different API and a Marketplace subscription ([Microsoft](https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/claude-models)) |
| **gpt-5.4-mini**, no reasoning | Control; supports Azure's paid priority tier ([Microsoft](https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/priority-processing)) | Costs more; retires 2027-09-21 |

**Set the reasoning level before testing.** Use `AZURE_REASONING_EFFORT=none` or `low`. (Until 27 December the code dropped `none` instead of sending it; that is now fixed.) If it is left on `auto`, Luna would run at `medium`, where independent tests show 4.85 s to the first answer token, against 1.09 s without reasoning ([Artificial Analysis](https://artificialanalysis.ai/models/gpt-6-luna-low)). Deployments set to auto-upgrade would move to Luna automatically, so check that setting now.

## Real completion is unmeasured, and published agents often stop too early

**Project baseline (measured, small samples).** Of 40 saved runs on the old code, 21 ended "done", 17 hit the step limit and 2 have no recorded ending. That is not a 53% success rate: nobody checked the results independently, and two Calculator "successes" took no action because an old answer was on screen. The recent fixes helped in a synthetic Calculator test. With unrelated screen changes, success went from 0/4 to 3/3; with shifting buttons, from 0/1 to 3/3. The fixes have not yet been run with real clicks on a real desktop.

**Published results (measured by each paper's authors).** Four findings bear directly on this project; "pp" means percentage points.

- **False "done" dominates.** In one study, 86-96% of failed runs ended in an incorrect "done". Adding a model judge barely reduced that share, yet removing the completion gate cut Windows success by 9.1 pp. On a Linux benchmark with a tight step limit, the gate slightly hurt one model ([VLAA-GUI](https://arxiv.org/html/2604.21375)).
- **Code checks beat model judges.** Checkers that read application state matched human labels on 113 of 120 runs; a model judge matched 95 ([study](https://arxiv.org/pdf/2605.19769)).
- **The harness matters.** The closest published match to this project, Hybrid Computer Use, scored 80.86% against 71.89% for a rival driver using the same model, with 29% fewer steps. It batches accessibility actions, re-checks targets and returns what changed. It used the much stronger GPT-5.4 on 111 of 154 WindowsAgentArena tasks ([paper](https://arxiv.org/html/2610.41432)).
- **Direct tools help.** Adding code or application commands to clicking gave roughly 4-10 pp ([CoAct-1](https://arxiv.org/html/2508.03923), [UFO2](https://arxiv.org/html/2504.14603v2)). Some models overuse them, so offer only a few ([ToolCUA](https://arxiv.org/html/2605.12481v1)).

**Inference:** true success may be lower than 21/40, and harness work should pay off before a redesign. No published benchmark result for gpt-4.1-mini was found, so do not assume gains of the same size.

### Three attributions to correct in the project documents

| Source | What the project says | What the evidence supports |
|---|---|---|
| **Agent S3** | Flat loop with per-step reflection beat a hierarchy | Flat did win: 57.9% against 48.8%, in half the time, but with GPT-5. The 62.6% result also includes a coding agent. The higher headline scores need several runs from the same starting state ([S3](https://arxiv.org/html/2510.02250v2)). Simple reflection on recent steps gave no gain elsewhere ([OS-Symphony](https://arxiv.org/html/2601.07779)) |
| **UFO2** | Basis for combining the control tree with vision | Combining them helped only modestly: 23.4% to 26.6% with GPT-4o, no better than vision parsing alone. If the team cites its multi-action mode for batching, note that it saved steps (12%) while success stayed at 23.4%. The 51% step cut comes from a 10-task subset, and no wall time was measured ([UFO2](https://arxiv.org/html/2504.14603v2)) |
| **Set-of-Mark** (numbered boxes drawn on the screenshot) | Improves grounding, so every control is labelled | The paper tested visual grounding, not task completion ([paper](https://arxiv.org/abs/2310.11441)). In a 2026 Windows test, plain screenshot plus control tree beat it, 20.44% to 13.81% with Gemini 3 Flash ([WindowsWorld](https://arxiv.org/html/2604.27776)). Treat it as an open test |

## Latency is mostly the number of model calls

**Project baseline (measured).** The step model call took **76% of run time**, against 12% waiting for the screen to settle and 1% acting. Step calls had a median of 3.5 s and a 95th percentile of 12.7 s. On the old code, 42% of instrumented step time went to steps that were then discarded; the guard fixes target that waste.

| Lever | Evidence | Verdict |
|---|---|---|
| **Several actions per call** | Local: four correct clicks in one 3.4 s call, against about 10 s for four calls (n=6) | Largest gain for in-task time, only where actions can be grouped |
| **Faster cold start** | Local: 12.8-13.1 s to first decision with the installed OpenAI library, 6.8-7.0 s with direct HTTP (n=2 and n=3). About 1 s of the gap is a fixed pause in the first test. **Update, 27 December:** the direct client is now built; under realistic start-up work the median fell from 15.2 s to 9.1 s (six runs each). The slow import is reported fixed in v3.16.1 ([issue](https://github.com/openai/openai-python/issues/2819)) | Done; helps once per launch |
| **Newer model** | Independent, not Azure: first token 2.60 s for gpt-4.1-mini ([source](https://artificialanalysis.ai/models/gpt-4-1-mini)), 1.09 s for Luna without reasoning | Perhaps 1-1.5 s per call (inference) |
| **Replay of known tasks** | 60% less time in one system ([EchoPath](https://arxiv.org/html/2609.16635)); unchecked replay fell to 9.1% success in another ([DeltaReplay](https://arxiv.org/html/2610.11707)) | Later, and only with checks |
| **Low-detail images** | No clear local gain. On gpt-4.1-mini, low and high detail share the same size limits ([OpenAI](https://developers.openai.com/api/docs/guides/images-vision)) | Drop it; send fewer pixels or no image |

A trivial text call already takes 1.1-1.5 s, so **sub-second decisions through a hosted model are not a realistic goal**. Aim for fewer decisions per task.

## Recommended architecture: one guarded loop around typed actions

```mermaid
flowchart TD
  T[Task] --> C[Task contract: success checks, allowed apps, budget]
  C --> O[Observer: cached control tree, target-window image, redaction]
  O --> P[Planner: one model call, 1-4 typed actions]
  P --> G{Policy gate}
  G -->|irreversible| H[Human approval]
  G -->|blocked| X[Stop and report]
  G -->|allowed| E[Guarded executor: re-check target, act, receipt]
  H --> E
  E -->|receipt matches, more actions| E
  E -->|mismatch or batch finished| L[State and loop breaker]
  L -->|continue| O
  L -->|stuck| S[Stronger model]
  S --> G
  L -->|claims done| V[Verifier: state checks, then model judge]
  V -->|not proven| O
  V -->|verified, failed or unverified| R[Result and trace]
```

- **Task contract.** Written before acting. It records the starting state, so an old Calculator answer cannot count as success.
- **Observer.** Reads UI Automation (UIA), the Windows accessibility interface that lists controls. One cached request cut a 77-control read from 203 to 115 ms locally. It captures only the target window and blanks password fields and deny-listed windows before upload.
- **Policy gate.** Code, not prompt text. *Allow* reading and navigation. *Ask* before send, delete, overwrite, buy or install. *Block* credential entry and security settings. Today, risk is detected by keywords and nothing asks the user.
- **Guarded executor.** Keep the existing single-writer executor. Replace positional IDs such as `E7` with a stable identity: window, automation ID, role, name and parent path. If there are zero or several matches, look again and never guess. Prefer direct UIA commands to mouse clicks.
- **Receipts.** Each action states its expected effect, such as "field value is 23". This replaces "screen changed", which was true for 178 of 179 clicks and so tells us nothing.
- **Loop breaker.** Two identical actions without effect force a different method; three identical screens force a new strategy ([VLAA-GUI](https://arxiv.org/html/2604.21375)) or a stronger model.
- **Verifier.** Reads files, processes or control values first, and uses a model judge only for the rest. "Unverified" is never shown as success.

A batch must end before any irreversible action, navigation, or control that is not yet visible.

### What not to build

**No manager/worker hierarchy.** Removing it raised Agent S2's success and roughly halved its time ([S3](https://arxiv.org/html/2510.02250v2)). **No Best-of-N on a live desktop.** Running a task several times and keeping the best attempt needs identical starting states, and real emails or deletions cannot be replayed. **No local vision model on this laptop** (i5-13500H, Iris Xe, 16 GB). Reading one screenshot would take an estimated 4 s or more on even a 2B-class model, before any output. That is a rough inference from similar hardware, partly from a page the researchers could not open, not a test on this machine.

## Experiment backlog

Effort is in person-days (pd) and is an estimate. The thresholds are proposed decision rules. "Suite" means 16 tasks run 5 times each.

| # | Hypothesis | Measure | Success threshold | Effort |
|---|---|---|---|---|
| 1 | Self-reported "done" overstates success | State checks on the suite | Checkers correct on every known-good and known-bad state | 18 pd with harness |
| 2 | **Done.** Library loading causes the slow start | 10 launches each: current library, 3.16.1 or later, direct HTTP | First decision in 8 s or less, no test failures. Result: 9.1 s median, 7.3 s best, so narrowly missed | Spent |
| 3 | A successor is faster and no less reliable | Suite per model; call median and p95 | Median call 25% faster; success and false-success no worse | 8 pd |
| 4 | Receipts and a loop breaker stop wasted steps | Runs hitting the step limit; receipt accuracy | 30% fewer limit hits; receipts 95% correct | 5 pd |
| 5 | Guarded batches cut task time safely | Task time, batch aborts, wrong-control actions | 25% lower median time, zero wrong controls, no success drop | 6 pd |
| 6 | State evidence beats the same-model verifier | False-success rate over about 90 "done" claims | Below 5%; under 5% of correct finishes rejected | 4 pd |
| 7 | Set-of-Mark or the image is unnecessary when UIA is rich | Tree only, tree + plain image, tree + marks | Keep the cheapest input with no success drop | 4 pd |
| 8 | A stronger model rescues stuck runs | Escalate only on loop-breaker triggers | Rescues 30% of stuck runs; 20% of steps or fewer escalated | 5 pd |
| 9 | About five typed tools shorten tasks | With and without tools for apps, files and settings | 25% fewer steps, no new unsafe actions | 8 pd |
| 10 | Users repeat enough tasks to justify replay | Repeat rate in logs, then a prototype | Build only if 30% repeat; then 40% less time | 2 + 10 pd |
| 11 | Azure's Decisions API picks controls faster | Choice accuracy and time against a normal call | 30% faster at equal accuracy | 3 pd |

Experiment 11 is optional and outside the timeline below. Experiment 8 has outside support: escalating from a small to a large model reached 58.2% success at 4.5 s per request, against 60.1% at 8.3 s for the large model alone ([StepWise](https://arxiv.org/html/2604.27151)). That was not on Windows. Experiment 11 also needs a different region if the resource is in East US 2 ([Microsoft](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/decisions)).

## Ideal solution

The ideal is the full diagram plus 30 or more benchmark tasks, automated nightly runs, typed tools, model escalation and verified replay. The agent runs in a separate virtual machine or under a separate low-privilege account. OpenAI and Anthropic both advise isolation, allow-lists and human confirmation ([OpenAI](https://developers.openai.com/api/docs/guides/tools-computer-use), [Anthropic](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool)). It also needs continuous integration (CI: tests on every change), staged releases with rollback, trace retention limits, cost and latency alerts, and an outside security review.

## Minimum viable implementation

The minimum version keeps the safety and testing practices but narrows the scope:

- 16 resettable tasks with state checks, on one separate machine or cloud VM. The development laptop runs Windows Home, which lacks Windows Sandbox ([Microsoft](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/)).
- Basic CI running the existing 71 tests, with exact library versions locked. `requirements.txt` sets version ranges but does not lock exact versions.
- An approval prompt, a short app allow-list, target-window capture and redaction.
- The successor model, receipts, a loop breaker, and batches of up to four reversible actions.

It leaves out replay, typed tools, escalation and unattended use. **The tradeoff:** it suits supervised use in a few apps, and 80 runs reveal only large changes. By calculation, telling 60% from 80% success needs about 78 runs per version; 60% from 70% needs about 353.

## Realistic delivery timeline for this team

**These are estimates.** They assume each of the three engineers gives about two days a week. After review, meetings, context switching and support for other projects, that leaves about **4 productive person-days a week in total**. Confirm this first, because every date depends on it.

| Phase | Work, including tests and review | Effort | Dates (2027) |
|---|---|---|---|
| 0 | Land fixes, CI, cold start, supervised real-click run on a spare account with no private files | 8 pd | 4-15 Jan |
| 1 | VM, reset harness, 16 checked tasks, true baseline | 18 pd | 18 Jan-19 Feb |
| 2 | Approval, allow-list, redaction | 12 pd | 22 Feb-12 Mar |
| 3 | Model comparison, switch, rollback test | 8 pd | 15 Mar-2 Apr |
| 4 | Receipts, loop breaker, batching, **minimum release** | 14 pd | 5-30 Apr |
| 5 | Suite to 30 tasks, completion gate, tools, input test, escalation, bug-fixing | 36 pd | May to mid-July |
| 6 | Replay if justified, deployment, pilot, security review and fixes | 30 pd | Mid-July to late Sept |

A fair range is **late April to early June** for the minimum version and **September to December** for the ideal one. Phase 3 leaves only 12 calendar days before retirement. Two precautions reduce that risk: run screenshot-only latency probes of the candidates in January, and if safety work is late on 12 March, start the model comparison anyway while keeping batching off.

No specialists are available, so each person absorbs extra roles:

| Person | Main work | Also absorbs | Main risk |
|---|---|---|---|
| Full-Stack Engineer | Executor, guard, receipts, batching | QA lead: checkers and release sign-off | Tests own code; someone else must review the checkers |
| Backend & Cloud Engineer | VM, CI, model access, telemetry | DevOps/SRE (deployment and uptime) and Security | Overloaded in phases 1-3; the likely bottleneck |
| Frontend Engineer & Graphic Designer | Approval screen, run viewer, result states | Product: task selection, user feedback, exploratory QA | Design work on other projects interrupts testing |

Skipping the benchmark would save about five weeks but leave every later choice unproven. Skipping the safety gates would save about three. That is a poor trade: in one saved run the agent typed over the user's open `.env` secrets file, though the change was not saved to disk.

## Limits and open questions

- **Small local samples.** Most latency tests used 3-8 calls, and the before/after tests used a drawn Calculator. The old-code runs do not describe the current code.
- **Limited transfer.** Most papers report their own results, often single runs with stronger models. Gains should not be added together.
- **Unknown Azure speed.** No Azure latency figures were found for the candidates at low or no reasoning. No independent comparison of Haiku 5.5 and Luna was found, nor a non-reasoning latency figure for Haiku.
- **Conflicting Microsoft pages.** The [priority-processing guide](https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/priority-processing) omits gpt-4.1-mini, while the [pricing page](https://azure.microsoft.com/en-us/pricing/details/azure-openai/) lists it. Ask Azure support.
- **Unverified.** Whether GPT-6 models accept `temperature`; whether Azure supports OpenAI's faster WebSocket mode; whether Windows Home supports child sessions; the current status of Windows 365 for Agents; and whether Electron apps reliably expose their controls to this agent.
- **Data handling.** The agent already sends `store=false`, but Microsoft says this is not a guarantee of zero retention ([Microsoft](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/responses)). Local traces also need a retention limit.
- **Questions for the team.** Which 16 tasks matter most to users? How often do tasks repeat? Which Azure region and deployment type are in use? Who may approve an irreversible action?

## Conclusion

Batching, escalation and replay all rest on one ability: predicting an action's effect and checking it in code. Building that check once serves both goals, because it catches false success and removes model calls. The April retirement date also gives the benchmark a deadline, since it is the only sound way to choose the replacement.
