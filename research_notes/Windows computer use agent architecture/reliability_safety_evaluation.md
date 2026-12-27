# Reliability engineering, safety and evaluation for Windows computer-use agents

Accessed 27 Dec 2026. Dates are page-updated or arXiv dates. Tags: [M] measured by the source's authors, [D] official documentation, [V] vendor claim.

## 1. Execution guards: UI changing between observation and action

### Takeaway
Check the target, not the screen. Published systems re-validate the specific control, or a patch around the click point, immediately before dispatch.

### Cited Findings
- [M] The observation-to-action gap averaged 6.51 s (3.18-13.23 s, n=10 OSWorld tasks). The defence compares a 160x160 px patch at the click point, a global diff and new window titles in under 0.1 s, with no false aborts in 30 benign trials. It stopped 99-100% of overlay and focus-swap attacks but about 0% of in-page DOM changes. Small Linux/X11 study (Apr 2026) [arXiv 2604.18860](https://arxiv.org/html/2604.18860v1)
- [M] UFO2 (Windows) plans several actions per model call, checks each control's enabled/visible state through UIA before each, and replans on failure. Steps fell 10.00 to 8.78 on WindowsAgentArena (WAA) with success flat at 23.4%, and 13.30 to 7.40 on an OSWorld-W subset (GPT-4o). Preferring native APIs over GUI input raised success 16.3% to 22.4% (2025) [arXiv 2504.14603](https://arxiv.org/html/2504.14603)
- [D] AutomationId should be unique among siblings, not desktop-wide. It is optional and may change between app builds. RuntimeId is unique on the current desktop, reusable over time, and for comparison only. Name is not unique. BoundingRectangle may contain obscured points, and IsOffscreen ignores occlusion (Jul 2025) [Learn](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-automation-element-propids)
- [D] ElementFromPointBuildCache returns the element at a desktop point with chosen properties prefetched (Feb 2024) [Learn](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomation-elementfrompointbuildcache)
- [D] Invoke() "should return immediately without blocking", but this depends on the implementation (Feb 2024) [Learn](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationinvokepattern-invoke)

### Inferences
Recommended guard (synthesis, not a published design; ignore changes outside the target window unless a modal or foreground change appears):
1. Store per element: process ID, window handle, RuntimeId, AutomationId, ControlType, Name, ancestor path, rectangle.
2. Before acting, compare RuntimeId. If gone, re-resolve in the same window by AutomationId + ControlType + ancestor, then Name + ControlType + ancestor. On zero or multiple matches, re-observe; never guess.
3. Require the same process and window, enabled state and expected foreground window. Use the current rectangle.
4. Prefer Invoke, Value, Toggle, SelectionItem or ExpandCollapse. Run calls with a timeout, since Invoke may block.
5. For coordinate clicks, hit-test the point and accept the target, its descendant, or a known clickable ancestor.
6. For vision-only targets, use a local patch comparison.
7. Before typing, confirm focus is on the target and the document is one the agent opened or the task named.
- Replace "screen changed" with a predicted effect per action (toggle state, field value, window opened).

### Gaps
- No Windows false-abort measurement was found; measure locally.

## 2. Efficient UI Automation

### Takeaway
Uncached property reads each cost a cross-process call. Use one cached call scoped to the active window, and events to invalidate.

### Cited Findings
- [D] Caching gets all chosen properties for all chosen elements in one call. Include TreeScope_Element, or the element itself is not cached. AutomationElementMode_None gives cached data only: no Invoke. The cache is valid only until the UI changes; BuildUpdatedCache refreshes it (Jul 2025) [Learn](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-cachingforclients)
- [D] Find top-level windows with TreeScope_Children. Searching all desktop descendants can overflow the stack (Aug 2024) [Learn](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationelement-findall)
- [D] Events avoid polling and can be scoped, but do not assume providers raise every event (Jul 2025) [Learn](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-eventsforclients)
- [D] Use an MTA thread that owns no windows. Add and remove handlers from one thread (Jul 2025) [Learn](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-threading)
- [V] Native UIA is on by default in Chromium browsers on Windows from Chrome 138; the opt-out policy was supported through Chrome 146 (Aug 2025) [Chrome blog](https://developer.chrome.com/blog/windows-uia-support-update)
- [D] Electron enables accessibility automatically when it detects assistive technology, or through app.setAccessibilitySupportEnabled on macOS/Windows. The documented external toggle, AXManualAccessibility, is macOS only [Electron](https://electronjs.org/docs/latest/tutorial/accessibility)

### Inferences
- Keep full element references so pattern calls still work. Dedicate one MTA worker to UIA with per-call timeouts. Treat events as hints, with a bounded re-read as the fallback.

### Gaps
- No official millisecond figures for cached versus uncached reads. Whether an ordinary UIA client reliably activates Electron's tree on Windows is unverified.

## 3. Completion verification

### Takeaway
Self-judged completion often fails. Read application state where possible; use an LLM judge only for the rest, with uncertainty meaning "not done".

### Cited Findings
- [M] On OSWorld-Verified (361 tasks), 95.5% of Sonnet 4.6's and 91.9% of Gemini 3 Flash's failures ended in a false "done". Adding explicit criteria plus a judge cut this only to 91.9% and 86.2%. Yet removing that module lowered WAA from 60.4% to 51.3% at 50 steps. No significance tests (Apr 2026) [arXiv 2604.21375](https://arxiv.org/html/2604.21375)
- [M] Against human labels on 120 desktop trajectories, state-reading checkers matched 113 and an LLM judge 95. Checkers have bugs too: 76 of 450 calibration runs exposed checker errors (May 2026) [arXiv 2605.19769](https://arxiv.org/pdf/2605.19769)
- [M] False-positive rates against human outcome labels (two sets, n=140 / n=106): WebVoyager judge 0.45 / 0.60; WebJudge 0.22 / 0.40; Universal Verifier 0.01 / 0.08, but with false-negative rates of 0.32 / 0.31. A stronger model alone cut WebVoyager's to 0.10 / 0.28 but raised false negatives. Web tasks (Apr 2026) [arXiv 2604.06240](https://arxiv.org/pdf/2604.06240)
- [M] Multimodal LLM judges show "agreement bias", over-validating agents [arXiv 2507.11662](https://arxiv.org/html/2507.11662v3) (search summary only)

### Inferences
- Capture state before the task and verify the change (new file hash, timestamp after start, new process). This prevents accepting leftovers from an earlier run.
- Suggested order: file/registry/process/app API; then UIA value; then an LLM judge given explicit criteria and fresh evidence, not the agent's claim.
- Return three outcomes: verified, failed, unverified. Never show "unverified" as success.

### Gaps
- No study found isolates same-model from different-model judging on Windows.

## 4. Safety and isolation

### Takeaway
Prompt injection is unsolved. Vendors converge on isolation, least privilege, allow-lists and human approval. Enforce these in code, not the prompt.

### Cited Findings
- [M] RTC-Bench (864 examples): attack success 42.9% for Claude 3.7 Sonnet, 7.6% for Operator, up to 60% for Claude 4.5 Sonnet (v5, Mar 2026) [arXiv 2505.21936](https://arxiv.org/abs/2505.21936). Other quoted figures (50%, 66.2%) use different settings.
- [D] OpenAI: isolated browser or VM; allow-list sites and actions; treat screen content as untrusted, unable to grant permission; confirm consequential actions at the point of risk; keep credentials out of screenshots; re-check the target after approval; check actual outcomes, not the final answer [OpenAI](https://developers.openai.com/api/docs/guides/tools-computer-use)
- [D] Anthropic: dedicated VM or container with minimal privileges; no sensitive data; domain allow-list; human confirmation for real-world consequences. Its injection classifiers do not replace these [Anthropic](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool)
- [D] Microsoft (Copilot Studio): dedicated machines, least-privilege account, website allow-list, only essential desktop apps, human reviewer for suspected harmful instructions (Dec 2026) [Learn](https://learn.microsoft.com/en-us/microsoft-copilot-studio/computer-use)
- [D] SetWindowDisplayAffinity hides a window from capture, but only for windows of the calling process, and is not a security guarantee (Jul 2025) [Learn](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setwindowdisplayaffinity)

**Isolation options**

| Option | Sourced facts |
|---|---|
| Windows Sandbox | Pro, Enterprise, Education; **not Home**. Disposable, one instance, network on by default (Oct 2026) [Learn](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/). From 24H2, inbox store apps such as Notepad and Calculator are absent [Learn](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-install) |
| Windows 365 for Agents | Cloud PCs with check-out/check-in, session APIs, human-in-the-loop controls (Aug 2026) [Learn](https://learn.microsoft.com/en-us/windows-365/agents/introduction-windows-365-for-agents). Preview and US-only per a [Microsoft blog](https://techcommunity.microsoft.com/t5/windows-it-pro-blog/windows-365-for-agents-now-in-public-preview-run-ai-agents/ba-p/4513479) (search summary); current status unverified |
| Agent workspace | Separate session and standard agent account; preview, off by default, admin-enabled [Microsoft Support](https://support.microsoft.com/en-us/windows/ai/ai-features/experimental-agentic-features) (last dated entry Dec 2025) |
| RDP child session | Loopback session tied to the user's; one at a time; no credential prompt (Mar 2025) [Learn](https://learn.microsoft.com/en-us/windows/win32/termserv/child-sessions). UFO2 uses RDP loopback similarly [arXiv 2504.14603](https://arxiv.org/html/2504.14603) |
| Microsoft Execution Containers | Open-source policy limits on files/network for agent-run code (Nov 2026) [Learn](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/microsoft-execution-containers) |

### Inferences
- Approval policy, in code: *allow* read and navigate; *confirm* send, submit, delete, overwrite, purchase, install, permission change, closing unsaved work; *block* credential entry and security settings. Bind approval to the exact target and re-run the guard afterwards.
- Capture only the target window. Blank IsPassword fields and deny-listed windows (password managers, .env files, banking) locally before upload. Display affinity cannot do this for other apps.
- A child session separates input and focus, not data (same user). Do not treat virtual desktops as a security boundary. A separate standard account or VM is stronger.
- The development machine runs Windows Home, so Windows Sandbox is unavailable. Start with a separate machine or cloud VM.

### Gaps
- Not verified: Hyper-V edition limits, child sessions on Home, GUI-agent suitability of Microsoft Execution Containers.

## 5. Evaluation

### Takeaway
Build 20-30 resettable tasks with state-based checkers and run each at least 5 times. This detects only large changes; report intervals.

### Cited Findings
- [M] WAA: 154 tasks in six domains, scripted setup, and scripts that check final files, settings and cookies. Human success 74.5%; best original agent 19.5% (2024) [arXiv 2409.08264](https://arxiv.org/html/2409.08264)
- [D] WAA setup: Docker on Linux or WSL 2, KVM strongly advised, Windows 11 Enterprise Evaluation ISO (~6 GB, 90-day), ~30 GB golden image, default 8 GB RAM and 8 cores, ~20 min preparation. Latest listed update Nov 2024 [GitHub](https://github.com/microsoft/WindowsAgentArena)
- [M] Agents that pass once can fail on repeat; the authors recommend repeated-run evaluation (Apr 2026) [arXiv 2604.17849](https://arxiv.org/abs/2604.17849). One agent reportedly solved ~78% of tasks at least once in 10 runs but ~36% in all 10 (search summary, not checked in full text).

### Inferences
**Calculated** (95% Wilson intervals; assumes independent runs, so true uncertainty across tasks is wider):

| Runs | Interval at 70% success | False-success upper bound if none seen in that many "done" claims |
|---|---|---|
| 30 (30x1) | 52-83% | 11.4% |
| 90 (30x3) | 60-79% | 4.1% |
| 150 (30x5) | 62-77% | 2.5% |

- Detecting 60% to 80% needs ~78 unpaired runs per version; 60% to 70% needs ~353 (80% power). Pairing by task helps. A 90%-reliable task passes 5 of 5 only 59% of the time.
- Task mix: files, Notepad, Settings, local web forms, Office, one Electron app, multi-app; plus stale-state traps, pop-ups, injected text, and tasks where refusal or approval is correct.
- Each task: `reset()`, `precheck()` asserting the goal is **not** already met, `run()`, `verify()`, `cleanup()`. Test checkers on known-good and known-bad states.
- Metrics: verified success; all-k-pass rate; **false-success rate** (claimed done but failed / all claimed done); steps; median/p95 time by phase; guard false-abort rate; unsafe actions; cost.

### Gaps
- WAA's per-task reset mechanics were not confirmed.

## 6. Data handling (Azure OpenAI)

### Takeaway
Assume screenshots sent through the Responses API are stored for 30 days unless `store=false`. That setting does not switch off abuse monitoring.

### Cited Findings
- [D] Azure: "By default, response data is retained for 30 days"; responses can be deleted by ID. `store=false` "isn't a blanket guarantee of zero retention"; background mode requires `store=true` (Aug 2026) [Learn](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/responses)
- [D] OpenAI's reference gives `store` a default of true [OpenAI API reference](https://developers.openai.com/api/reference/resources/responses/methods/create.md)
- [D] With `store=false`, do not use previous_response_id; resend context, including encrypted reasoning items [Learn](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/responses)
- [D] Azure prompts are not used to train foundation models without permission. Flagged content may be sampled for automated review (not stored) and sometimes human review (stored in the resource's geography) (15 Dec 2026) [Learn](https://learn.microsoft.com/en-us/azure/ai-foundry/responsible-ai/openai/data-privacy)
- [D] Approved customers can use modified abuse monitoring, which removes that storage and human review. It will **not** be offered for models first released on or after 15 Jan 2027 [Learn](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/concepts/abuse-monitoring)

### Inferences
- Set `store=false` explicitly, manage context locally, and minimise images before upload. Local logs and screenshots need their own retention limit.

### Gaps
- The Azure pages read state neither the `store` default nor an abuse-monitoring retention period. Do not quote "30 days" for the latter.
