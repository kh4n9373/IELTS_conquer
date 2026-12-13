# Agent-harness design for AI tutors in an IELTS web app

Research date: 2026-11-21. Scope: product requirements and decision criteria only; no code, implementation plan or detailed architecture.

Labels:
- **VERIFIED**: stated in an official Anthropic source linked on that line.
- **ASSUMPTION**: a premise about this product or its users that has not been confirmed.
- **HYPOTHESIS**: a testable prediction, to be confirmed with evals or a pilot.
- **RECOMMENDATION**: a proposed product decision derived from the findings.

## How do the official docs describe the agent loop, tools, Skills, subagents, memory, hooks, permissions, MCP, context management/compaction, sessions and checkpoints?

### Takeaway
A harness is the runtime around the model: it runs the tool loop and manages context, permissions, sessions and extensions. The most important product distinction is that **instructions, Skills and memory influence the model, while permission rules, hooks, sandboxes and backend code enforce behavior.**

### Cited Findings

**Harness options**
- **[VERIFIED]** Anthropic separates four ways to build: Agent SDK (Claude Code's agent embedded in a process you operate), Claude Code CLI (interactive development), Client SDK (direct API access; you write or use a tool runner for the loop), and Managed Agents (Anthropic-hosted harness, with sessions in an Anthropic-managed or self-hosted sandbox) — [Agent SDK overview](https://code.claude.com/docs/en/agent-sdk/overview)
- **[VERIFIED]** Managed Agents is in beta and is described as best for long-running and asynchronous work; the Messages API is described as best for custom agent loops and fine-grained control — [Managed Agents overview](https://platform.claude.com/docs/en/managed-agents/overview)

**Concept reference**

| Concept | What the official docs say | Source |
|---|---|---|
| Agent loop | **[VERIFIED]** Claude receives the prompt, evaluates, optionally calls tools, receives results and repeats until it produces a response with no tool calls. The final result reports usage, cost and session ID. | [Agent loop](https://code.claude.com/docs/en/agent-sdk/agent-loop) |
| Tools | **[VERIFIED]** Built-in tools cover files, search, shell, web, discovery and orchestration. Apps can add custom tools and MCP tools. Read-only tools can run concurrently; state-changing tools run sequentially. | [Agent loop](https://code.claude.com/docs/en/agent-sdk/agent-loop) |
| Skills | **[VERIFIED]** Packaged instructions and optional resources that load progressively: metadata about 100 tokens per Skill, instructions under 5k tokens when triggered, further resources only when accessed. | [Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview) |
| Subagents | **[VERIFIED]** Separate agent instances offering context isolation, parallelization, specialized instructions and tool restrictions. Only the final message returns to the parent. | [SDK subagents](https://code.claude.com/docs/en/agent-sdk/subagents) |
| Memory | **[VERIFIED]** CLAUDE.md (human-written) and auto memory (Claude-written) carry knowledge across sessions, but are "context" and "aren't enforced configuration." Auto memory is machine-local. | [Memory](https://code.claude.com/docs/en/memory) |
| Hooks | **[VERIFIED]** Callbacks at lifecycle events that can block, modify, log, require approval or add context. They run in the application process and do not consume context. | [Hooks](https://code.claude.com/docs/en/agent-sdk/hooks); [Agent loop](https://code.claude.com/docs/en/agent-sdk/agent-loop) |
| Permissions | **[VERIFIED]** Evaluation order is hooks, deny rules, ask rules, permission mode, allow rules, then the app's approval callback. | [Permissions](https://code.claude.com/docs/en/agent-sdk/permissions) |
| MCP | **[VERIFIED]** An open standard for connecting agents to external tools and data. MCP tools require explicit permission, and tool search defers their schemas by default. | [SDK MCP](https://code.claude.com/docs/en/agent-sdk/mcp) |
| Context and compaction | **[VERIFIED]** Context accumulates across turns. Near the limit, older history is summarized, so "specific instructions from early in the conversation may not be preserved." | [Agent loop](https://code.claude.com/docs/en/agent-sdk/agent-loop) |
| Sessions | **[VERIFIED]** A session is the conversation history, which can be continued, resumed or forked. Sessions persist "the conversation, not the filesystem." | [Sessions](https://code.claude.com/docs/en/agent-sdk/sessions) |
| Checkpoints | **[VERIFIED]** File checkpointing rewinds files changed through file-edit tools. It does not rewind the conversation, most Bash changes, most subagent edits, or remote files. | [File checkpointing](https://code.claude.com/docs/en/agent-sdk/file-checkpointing) |

**Enforcement details that affect product requirements**
- **[VERIFIED]** An allowed-tools list pre-approves tools but does not restrict the others; unlisted tools remain available and fall through to the permission mode. A locked-down agent pairs an allow list with the "don't ask" mode — [Permissions](https://code.claude.com/docs/en/agent-sdk/permissions)
- **[VERIFIED]** Even in "don't ask" mode, calls that need no approval still run, including file reads inside working directories and the Agent tool — [Permissions](https://code.claude.com/docs/en/agent-sdk/permissions)
- **[VERIFIED]** On most events, a hook callback that fails lets the action continue unless it is explicitly configured to block on failure — [Hooks](https://code.claude.com/docs/en/agent-sdk/hooks)
- **[VERIFIED]** Hooks may not fire when an agent reaches the max-turn limit — [Hooks](https://code.claude.com/docs/en/agent-sdk/hooks)
- **[VERIFIED]** Claude can use a built-in general-purpose subagent without any app-defined subagent, and forks are available unless denied — [SDK subagents](https://code.claude.com/docs/en/agent-sdk/subagents)
- **[VERIFIED]** Restricting the Skills list hides other Skills from the model, but does not restrict subagents or direct dispatch. Sending `/<name>` in a prompt runs a user-invocable Skill even if the list omits it — [SDK Skills](https://code.claude.com/docs/en/agent-sdk/skills)

### Inferences
- **[RECOMMENDATION]** Use this rule in the PRD: anything that must always be true (score, entitlement, data access, spend limit) is enforced outside the model. Prompts, Skills and memory may only shape teaching behavior.
- **[RECOMMENDATION]** Do not reuse "memory," "session" or "checkpoint" as product terms without defining them. A student's learning profile, a tutoring conversation and a test attempt are product records. They are not equivalent to harness memory, transcripts or file checkpoints.
- **[RECOMMENDATION]** Student-entered text must never be able to invoke a harness command or Skill. Test this explicitly, including messages beginning with `/`.

### Gaps
- Engineering and guide pages were read through a summarizing fetch, so their short quotations should be checked against the linked page before being reused verbatim. Product docs were returned in full.
- Harness features change quickly. Version-specific behavior should be rechecked when a build decision is made.

## Which of these are suitable or unsuitable for a multi-user web product, as opposed to a developer's local coding tool?

### Takeaway
The concepts transfer, but many **default implementations are local-developer shaped**. For a student-facing app, keep the loop, narrow app-defined tools, limits and audit events. Do not expose shell, general file access, local memory or open web access to tutors by default.

### Cited Findings
- **[VERIFIED]** The Agent SDK spawns a CLI subprocess that owns a shell, working directory and session files; "hosting it is not like hosting a stateless API wrapper." One session maps to one subprocess — [Hosting](https://code.claude.com/docs/en/agent-sdk/hosting)
- **[VERIFIED]** A suggested starting point is 1 GiB RAM, 5 GiB disk and 1 CPU per agent, and the docs call 1 GiB a floor rather than a ceiling — [Hosting](https://code.claude.com/docs/en/agent-sdk/hosting)
- **[VERIFIED]** Transcripts, memory files and working-directory artifacts live on local disk by default and do not survive a restart, scale-down or node move — [Hosting](https://code.claude.com/docs/en/agent-sdk/hosting)
- **[VERIFIED]** The hybrid session pattern fits work that spans many interactions with idle gaps, and requires a session store. That store mirrors transcripts only, and failed batches are dropped while the query continues — [Hosting](https://code.claude.com/docs/en/agent-sdk/hosting)
- **[VERIFIED]** In a shared container, default settings and memory loading "can leak one tenant's context into another tenant's session." The docs call for disabling filesystem settings and auto memory, and for per-tenant configuration, working directories and egress rules — [Hosting](https://code.claude.com/docs/en/agent-sdk/hosting)
- **[VERIFIED]** Skills in the SDK are filesystem artifacts discovered through setting sources, and disabling those sources stops them loading unless they are supplied another way, such as a plugin path — [SDK Skills](https://code.claude.com/docs/en/agent-sdk/skills). This creates a design tension with the tenant-isolation guidance above — [Hosting](https://code.claude.com/docs/en/agent-sdk/hosting)
- **[VERIFIED]** Inbound authentication belongs at a gateway in front of the agent; the agent should not validate user tokens. Tool credentials should stay out of the agent environment — [Hosting](https://code.claude.com/docs/en/agent-sdk/hosting)
- **[VERIFIED]** Third-party products may not offer claude.ai login or its rate limits unless previously approved, must use API-key authentication, and must not brand themselves as Claude Code — [Agent SDK overview](https://code.claude.com/docs/en/agent-sdk/overview)
- **[VERIFIED]** The Agent SDK is governed by the Commercial Terms, including when powering products for your own customers — [Agent SDK overview](https://code.claude.com/docs/en/agent-sdk/overview)

| Capability | Fit for student-facing tutors | Basis |
|---|---|---|
| Agent loop with bounded turns | **Suitable** | **[RECOMMENDATION]** Useful for retrieving context and composing feedback. |
| Narrow app-defined tools | **Suitable, preferred** | **[RECOMMENDATION]** Lets the backend enforce identity and scope. |
| Skills for teaching method | **Suitable** with vetted, versioned, first-party content | **[RECOMMENDATION]** Fits on-demand expertise; never student-authored. |
| Hooks or equivalent policy events | **Suitable** as one control layer | **[RECOMMENDATION]** Must not be the only audit or access control. |
| Compaction | **Suitable with limits** | **[RECOMMENDATION]** Never the source of record. |
| Session resume | **Conditional** | **[RECOMMENDATION]** Use only when conversational continuity has product value. |
| Subagents | **Conditional** | **[RECOMMENDATION]** Reserve for measured needs; see the next questions. |
| MCP | **Conditional** | **[RECOMMENDATION]** Useful for shared integrations; unnecessary for a few in-app tools. |
| CLAUDE.md and auto memory | **Unsuitable for student data** | **[RECOMMENDATION]** Keep learner memory in product storage under product rules. |
| File checkpoints | **Not a product feature** | **[RECOMMENDATION]** Scores and progress need database-level history. |
| Bash, general file tools, unrestricted web | **Unsuitable by default** | **[RECOMMENDATION]** High blast radius with no clear tutoring need. |
| Bypass-permission mode | **Unsuitable** in student-facing flows | **[RECOMMENDATION]** Docs limit it to isolated environments ([Permissions](https://code.claude.com/docs/en/agent-sdk/permissions)). |

### Inferences
- **[HYPOTHESIS]** A chat-style tutor that only needs a few backend tools may not need a full coding-agent runtime. A direct API loop may give lower infrastructure cost and a smaller attack surface, while the Agent SDK becomes more attractive if tutors need files, code execution or long-running work. Validate this in technical discovery.
- **[RECOMMENDATION]** Choose the runtime against these criteria: required tools, per-session memory and concurrency, cold-start latency, data-retention constraints, tenant isolation, operational capacity, and beta tolerance.

### Gaps
- No official benchmark was found for per-session cost or latency in a conversational tutoring workload.
- Expected concurrency for this product is unknown, so infrastructure cost cannot yet be estimated.

## What does Anthropic officially recommend about choosing a single agent with skills versus multiple agents or subagents?

### Takeaway
Anthropic's guidance consistently says to **start with the simplest system, try one agent with Skills first, and add agents only for a demonstrated need**. Its strongest multi-agent evidence comes from breadth-first research, which differs from a continuous personal tutoring relationship.

### Cited Findings
- **[VERIFIED]** "We recommend finding the simplest solution possible, and only increasing complexity when needed." — [Building effective agents, Dec 2024](https://www.anthropic.com/engineering/building-effective-agents)
- **[VERIFIED]** Workflows use predefined code paths, while agents dynamically direct their own process. Agents fit open-ended problems where the number of steps is hard to predict — [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)
- **[VERIFIED]** Agentic systems often trade latency and cost for better performance, and autonomy brings higher costs and possible compounding errors — [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)
- **[VERIFIED]** Routing classifies an input and sends it to a specialized follow-up task; evaluator-optimizer pairs generation with evaluation feedback — [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)
- **[VERIFIED]** Before scaling to multi-agent, "consider whether adding specialized skills to your single agent might achieve your accuracy requirements more efficiently" — [Common architecture patterns](https://claude.com/resources/guides/building-effective-ai-agents/common-architecture-patterns)
- **[VERIFIED]** The same guide maps high-control needs and limited budgets toward single agents or sequential workflows, and single domains with established workflows toward one agent with specialized Skills — [Common architecture patterns](https://claude.com/resources/guides/building-effective-ai-agents/common-architecture-patterns)
- **[VERIFIED]** Multi-agent is justified for context protection, parallelization and specialization, such as tool overload (often 20+ tools), conflicting system prompts or deep domain context — [When to use multi-agent systems, Jan 2026](https://claude.com/resources/articles/building-multi-agent-systems-when-and-how-to-use-them)
- **[VERIFIED]** Splitting by work type or role is described as often counterproductive; splitting by the context each task needs is usually effective. Specialized agents also add routing complexity, misrouting and prompt maintenance — [When to use multi-agent systems](https://claude.com/resources/articles/building-multi-agent-systems-when-and-how-to-use-them)
- **[VERIFIED]** A verification subagent works because it needs little context, but needs concrete criteria because verifiers can take shortcuts — [When to use multi-agent systems](https://claude.com/resources/articles/building-multi-agent-systems-when-and-how-to-use-them)
- **[VERIFIED]** Anthropic's research system beat a single agent by 90.2% on its internal research eval. The post also says domains requiring shared context or many inter-agent dependencies are a poor fit — [Multi-agent research system, Jun 2025](https://www.anthropic.com/engineering/multi-agent-research-system)
- **[VERIFIED]** Context should be treated as a finite resource. Compaction suits extended back-and-forth, structured notes suit milestone work, and multi-agent suits complex research where parallel exploration pays off — [Effective context engineering, Sep 2025](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)
- **[VERIFIED]** Cost figures differ by source and baseline: about 3 to 10 times single-agent tokens in the [multi-agent article](https://claude.com/resources/articles/building-multi-agent-systems-when-and-how-to-use-them); roughly 10 to 15 times single agents in the [architecture guide](https://claude.com/resources/guides/building-effective-ai-agents/common-architecture-patterns); and roughly 15 times **chat** in the [research-system post](https://www.anthropic.com/engineering/multi-agent-research-system).

### Inferences
- **[RECOMMENDATION]** Use "3 to 15 times, workload-dependent" only as a planning warning, and measure actual cost. None of these figures describes tutoring.
- **[RECOMMENDATION]** Do not use the 90.2% figure to justify multi-agent tutors. It measures a research workload that benefits from parallel exploration.
- **[HYPOTHESIS]** IELTS tutoring is closer to a shared-context task than to breadth-first research, because good coaching depends on the same learner goal, history and recurring errors across skills.

### Gaps
- No Anthropic source specifically evaluates single versus multi-agent architectures for education or tutoring.

## For this tutoring use case, when should there be one harness with several skills versus separate agents?

### Takeaway
**Recommended starting hypothesis: present five tutor experiences to students, but implement them as one shared tutoring harness with four skill packs and app-controlled routing.** Add an isolated agent only where a specific task passes the split criteria below.

### Cited Findings
- **[VERIFIED]** Skills add little context until triggered, because only metadata is loaded at startup — [Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview)
- **[VERIFIED]** A non-fork subagent does not receive the parent's conversation or system prompt; information must be passed explicitly — [SDK subagents](https://code.claude.com/docs/en/agent-sdk/subagents)
- **[VERIFIED]** Handoffs can lose fidelity, and in one Anthropic experiment coordination consumed more tokens than the actual work — [When to use multi-agent systems](https://claude.com/resources/articles/building-multi-agent-systems-when-and-how-to-use-them)
- **[VERIFIED]** Subagents can use different models, effort settings and tools — [SDK subagents](https://code.claude.com/docs/en/agent-sdk/subagents)
- **[VERIFIED]** Stable content is prompt cached, which reduces cost and latency for repeated prefixes — [Agent loop](https://code.claude.com/docs/en/agent-sdk/agent-loop)
- **[VERIFIED]** Anthropic recommends starting evals early with small samples (its team began with about 20 queries), combining LLM judges with human testing, and evaluating final state for stateful agents — [Multi-agent research system](https://www.anthropic.com/engineering/multi-agent-research-system)

**Options**

| Criterion | A. One harness + 4 skill packs | B. General tutor + isolated specialist tasks | C. Five independent agents |
|---|---|---|---|
| Learner continuity | Strong | Good if handoff is well specified | Weak unless a shared learner state is added |
| Tone and policy consistency | Strong | Good | Highest drift risk |
| Context isolation | Moderate | Strong for isolated tasks | Strong |
| Cost and latency | Lowest expected | Higher only on delegated tasks | Highest expected |
| Evaluation | One core suite + per-skill suites | Adds handoff evals | Five suites + routing and handoff evals |
| Independent release | Moderate | Good for specialist tasks | Strongest |
| Maintenance | Lowest | Moderate | Highest |
| Suggested stage | **MVP default** | **Add when evidence supports it** | Only with a proven need |

Comparative ratings are **[HYPOTHESIS]**, derived from the sources above, and need product evals.

### Inferences
- **[RECOMMENDATION]** Treat "Reading Tutor," "Writing Tutor," "Listening Tutor" and "Speaking Tutor" as **product modes first**. A student can experience specialists without the system running separate agents.
- **[RECOMMENDATION]** Let the app determine the active skill whenever it already knows the context, such as the current exercise. Use model-based routing only for open questions in the general tutor.
- **[RECOMMENDATION]** Split a capability into a separate agent only if at least one hard trigger is met and evals show a benefit that justifies the cost:
  1. **Different permission boundary:** it handles untrusted documents or needs tools the tutor must not have.
  2. **Context pollution:** it processes large material that the main conversation does not need.
  3. **Independent judgment:** an assessment should not be influenced by the coaching conversation.
  4. **Conflicting instructions:** one prompt cannot serve both behaviors reliably.
  5. **Materially different runtime:** for example, real-time speech versus asynchronous essay review.
  6. **Parallel value:** independent checks measurably improve quality.
- **[HYPOTHESIS]** The most likely first candidates for isolation are: (a) untrusted PDF extraction, (b) Writing or Speaking assessment that is independent from coaching, and (c) real-time Speaking if latency constraints differ.
- **[HYPOTHESIS]** Speaking may need a separate runtime because of its audio and latency needs, even if it shares the same learner profile and policies. This research did not evaluate voice stacks.
- **[RECOMMENDATION]** Whatever the structure, all tutors should share one learner profile contract, safety policy, feedback vocabulary and event log.

**Decision metrics to compare options**

| Dimension | Example measure (set targets during discovery) |
|---|---|
| Learning quality | Expert-rated feedback usefulness; improvement on repeated error types |
| Consistency | Agreement across tutors on the same learner facts and advice |
| Routing | Percentage of requests sent to the correct mode |
| Latency | Time to first useful response, per mode |
| Cost | Cost per active learner and per completed practice session |
| Safety | Injection success rate; cross-user leakage (target: zero) |
| Maintainability | Eval and prompt changes required per release |

### Gaps
- No target values exist yet for quality, latency or cost per learner; these depend on pricing and the business model.
- Whether students actually prefer named specialist tutors over one tutor is a user-research question.

## What product-level boundaries should separate deterministic backend behavior from AI behavior?

### Takeaway
**The backend owns facts, state and decisions with consequences. AI explains, coaches and proposes.** AI output must not directly change an official record.

### Cited Findings
- **[VERIFIED]** Anthropic distinguishes predefined workflows from model-directed agents, with workflows suited to well-defined tasks — [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)
- **[VERIFIED]** High-control needs favor single agents or sequential workflows — [Common architecture patterns](https://claude.com/resources/guides/building-effective-ai-agents/common-architecture-patterns)
- **[VERIFIED]** Skill scripts are described as providing deterministic operations, with instructions used for flexible guidance and code for reliability — [Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview)
- **[VERIFIED]** Compaction may drop earlier specifics — [Agent loop](https://code.claude.com/docs/en/agent-sdk/agent-loop). Session-store writes are best effort — [Hosting](https://code.claude.com/docs/en/agent-sdk/hosting)
- **[VERIFIED]** Anthropic suggests capturing needed results as application state and passing them to a fresh session, which is "often more robust" than moving transcript files — [Sessions](https://code.claude.com/docs/en/agent-sdk/sessions)

| Area | Deterministic backend owns | AI may do | AI must not do |
|---|---|---|---|
| Objective grading | Answer keys, accepted variants, raw scores, band conversion | Explain why an answer is right or wrong | Decide or override the result |
| Writing and Speaking assessment | Rubric version, stored attempt, score status, approval state | Produce a criterion-based **estimate** with evidence | Present an estimate as an official IELTS score |
| Progress and streaks | Rules, calculation, timezone, history | Describe the trend and motivate | Award, repair or edit progress |
| Permissions and plans | Identity, role, entitlement, quota | Explain a limit in plain language | Grant access or infer identity from chat |
| Analytics | Event definitions, metrics, cohorts | Summarize approved metrics | Invent or recalculate official metrics |
| Study plan | Constraints, saved plan, schedule state | Propose and explain a plan | Commit changes without a valid product action |
| Content | Approved item bank, versions, licensing status | Generate drafts or explanations | Publish to the item bank without review |
| Learner memory | Schema, consent, retention, deletion | Propose observations, such as a recurring error | Store sensitive data freely or treat inference as fact |
| Payments and account | All logic | Route to support or policy text | Take the action |

### Inferences
- **[RECOMMENDATION]** Requirement: every number shown as a score, streak, quota or progress metric must come from a backend record with a traceable source.
- **[RECOMMENDATION]** Requirement: AI writes occur only through narrow, validated product actions, and the backend can reject them.
- **[RECOMMENDATION]** Label AI assessment as practice feedback and store the model, prompt or Skill, and rubric versions with it, so results can be reviewed and compared.
- **[ASSUMPTION]** Reading and Listening items in this product have answer keys that can be graded deterministically. Open-response items would need separate rules.
- **[HYPOTHESIS]** AI Writing and Speaking estimates may be useful for practice before they are reliable enough to present as a band score. Measure agreement against qualified human raters before showing a precise band.

### Gaps
- IELTS scoring rules, trademark use and official descriptor licensing were outside this official Anthropic source set and need separate verification.
- The acceptable error margin for AI band estimates has not been defined.

## What guardrails are needed: student data isolation, tool permissions, prompt injection from uploaded PDFs, audit logs, cost limits and human approval?

### Takeaway
Use layered controls and assume a prompt can fail. The critical requirement is that **a compromised or mistaken tutor session cannot read another student's data, change official records, send data outward or spend without limit.**

### Cited Findings

**Isolation and access**
- **[VERIFIED]** Anthropic recommends security boundaries, least privilege and defense in depth, with credentials placed outside the agent boundary through a proxy — [Secure deployment](https://code.claude.com/docs/en/agent-sdk/secure-deployment)
- **[VERIFIED]** Agents can take unintended actions because of prompt injection or model error, and network controls can block exfiltration even if an injected instruction is followed — [Secure deployment](https://code.claude.com/docs/en/agent-sdk/secure-deployment)
- **[VERIFIED]** Standard containers share the host kernel; gVisor or VMs provide stronger isolation, and the docs note the extra isolation is often worth it for multi-tenant or untrusted-content workloads — [Secure deployment](https://code.claude.com/docs/en/agent-sdk/secure-deployment)
- **[VERIFIED]** Within a proxy allowlist, an agent can send data to any allowed domain, so only needed domains should be allowed — [Secure deployment](https://code.claude.com/docs/en/agent-sdk/secure-deployment)

**Prompt injection from uploads**
- **[VERIFIED]** Anthropic classifies malicious content inside documents or tool results as indirect prompt injection — [Mitigate jailbreaks and prompt injections](https://platform.claude.com/docs/en/test-and-evaluate/strengthen-guardrails/mitigate-jailbreaks)
- **[VERIFIED]** Recommended mitigations include delivering untrusted content in tool results, labeling its source, stating an untrusted-content policy, structurally encoding it, limiting data and action access, screening tool output, red-teaming and continuous monitoring — [Mitigate jailbreaks and prompt injections](https://platform.claude.com/docs/en/test-and-evaluate/strengthen-guardrails/mitigate-jailbreaks)
- **[VERIFIED]** Skills should come only from trusted sources, because malicious Skills can misuse tools or expose data — [Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview)

**Audit and observability**
- **[VERIFIED]** The SDK can export OpenTelemetry traces, metrics and logs. Prompt text and tool inputs are excluded by default — [Hosting](https://code.claude.com/docs/en/agent-sdk/hosting)
- **[VERIFIED]** Hooks can log tool calls, and a proxy can log traffic for audit — [Hooks](https://code.claude.com/docs/en/agent-sdk/hooks); [Secure deployment](https://code.claude.com/docs/en/agent-sdk/secure-deployment)

**Cost and runaway controls**
- **[VERIFIED]** Turn and budget limits have no default. Anthropic calls a budget "a good default for production agents" — [Agent loop](https://code.claude.com/docs/en/agent-sdk/agent-loop)
- **[VERIFIED]** A budget can be exceeded by the response that reaches it, plus spend from running subagents — [Agent loop](https://code.claude.com/docs/en/agent-sdk/agent-loop)
- **[VERIFIED]** Subagent depth defaults to 3 layers and concurrency to 20; both can be lowered — [SDK subagents](https://code.claude.com/docs/en/agent-sdk/subagents)
- **[VERIFIED]** There is no top-level session timeout or per-subagent wall-clock deadline — [Hosting](https://code.claude.com/docs/en/agent-sdk/hosting)
- **[VERIFIED]** After a session crash, the reported cost fields may be zeroed — [Agent loop](https://code.claude.com/docs/en/agent-sdk/agent-loop)
- **[VERIFIED]** Token cost typically exceeds container cost by an order of magnitude or more — [Hosting](https://code.claude.com/docs/en/agent-sdk/hosting)

**Human approval**
- **[VERIFIED]** Hooks and approval callbacks can require human approval for sensitive actions — [Hooks](https://code.claude.com/docs/en/agent-sdk/hooks); [Permissions](https://code.claude.com/docs/en/agent-sdk/permissions)

**Data handling and minors**
- **[VERIFIED]** Retained API data is not used for model training without express permission. Conversation content is not retained by default, except for Covered Models, which require 30-day retention — [API and data retention](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention)
- **[VERIFIED]** The Messages API, inline PDF support, prompt caching and client-side memory tool are ZDR-eligible. Agent Skills through the API, Files API, code execution, MCP connector, Batch and Managed Agents are not, except self-hosted Managed Agents — [API and data retention](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention)
- **[VERIFIED]** Even with ZDR, flagged inputs and outputs may be retained for up to 2 years, and data may be retained where law requires — [API and data retention](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention)
- **[VERIFIED]** Organizations whose products let minors directly interact with Anthropic API products should implement age verification, content moderation, monitoring and reporting, and educational resources. They must disclose that users are interacting with AI, and must comply with applicable child-safety and privacy laws. Anthropic may audit and can suspend or terminate accounts for continued violations — [Guidelines for organizations serving minors](https://support.claude.com/en/articles/9307344-responsible-use-of-anthropic-s-models-guidelines-for-organizations-serving-minors)

**Required guardrails**

| Risk | Product requirement | Label |
|---|---|---|
| Cross-student data access | Backend derives student identity from the authenticated session and scopes every tool; the model never supplies or selects a user ID | **[RECOMMENDATION]** |
| Shared runtime leakage | No shared writable memory, files or transcripts across students; test for leakage before launch | **[RECOMMENDATION]** |
| Excessive tool power | Per-mode tool allowlist, read-only by default, no shell or general web for tutors, deny by default | **[RECOMMENDATION]** |
| Malicious PDF | Treat all uploads as untrusted data; process them with no sensitive tools or learner history; scan, limit size and type, and quarantine failures | **[RECOMMENDATION]** |
| PDF changes behavior | A PDF may supply study content only. It cannot change tutor rules, scores, tools or data access | **[RECOMMENDATION]** |
| Copyrighted uploads | Define rights, retention and sharing rules; do not add uploads to the shared bank without review | **[RECOMMENDATION]** |
| Data exfiltration | Restrict outbound destinations; do not render untrusted external links or images automatically | **[RECOMMENDATION]** |
| Audit gaps | Keep an append-only product audit trail independent of the agent transcript: actor, student scope, mode, tool, decision, versions, cost, outcome | **[RECOMMENDATION]** |
| Sensitive logs | Redact logs, restrict access, and define retention and deletion | **[RECOMMENDATION]** |
| Runaway cost | Enforce limits per turn, session, student/day, plan and global kill switch; reconcile against provider usage | **[RECOMMENDATION]** |
| Degraded service | Show a graceful fallback when a cap or error occurs; never lose the student's work or attempt | **[RECOMMENDATION]** |
| High-impact changes | Human approval for score overrides, published content, bulk messages, refunds, data deletion or export exceptions | **[RECOMMENDATION]** |
| Harmful or wellbeing content | Define escalation for self-harm, abuse or distress disclosures, especially if minors are served | **[RECOMMENDATION]** |
| AI transparency | Clearly disclose AI tutors and AI-estimated feedback | **[RECOMMENDATION]** |
| Regressions | Require eval and red-team pass for model, prompt, Skill or tool changes, with rollback by version | **[RECOMMENDATION]** |

### Inferences
- **[ASSUMPTION]** Some learners may be under 18. If so, the minors guidance applies and age handling becomes a launch requirement rather than a later enhancement.
- **[ASSUMPTION]** The product will process essays, speech recordings, progress data and possibly identifying details, so these should be treated as personal data.
- **[HYPOTHESIS]** Voice recordings will need stricter consent and retention rules than text. Legal review should confirm this for each launch market.
- **[RECOMMENDATION]** Pre-launch gate: zero successful cross-student access in testing, red-team coverage for malicious PDFs, enforced per-user spending limits, a working kill switch, and a complete audit trail for all AI-triggered writes.
- **[RECOMMENDATION]** Choose data-retention requirements **before** choosing Skills, Files, MCP connector or Managed Agents, because several of them are outside ZDR.

### Gaps
- The guidelines article does not define "minor." A search excerpt of the Usage Policy defines it as anyone under 18, but the full policy text was not read in this research; verify before relying on it.
- Legal obligations depend on launch markets and were not researched, including Vietnam, the EU and US student-privacy rules.
- Anthropic's commercial retention policy page was not read separately; retention terms should be confirmed against the contract before launch.
- ZDR treatment of locally hosted, filesystem-based Skills in the Agent SDK was not explicitly documented in the pages reviewed; the non-eligible listing refers to the API Skills endpoints.
- No official benchmark was found for prompt-injection success rates on student-uploaded PDFs; this needs product-specific red-team testing.
