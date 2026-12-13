# Sprint 0 "Quy trình" Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stand up the GitHub-based process (labels, milestone, agents, commands, CI, branch protection, docs) and carry the parked S12/S7/S15 work through the full issue → Builder → Reviewer → Preview → CEO merge loop by 2026-12-20.

**Architecture:** GitHub is the only progress record: Sprint = Milestone, work = Issue, code = PR, squash-merged by the CEO. Machine-checkable rules live in GitHub Actions + branch protection; agent rules live in `.claude/agents/*.md`, `.claude/commands/*.md` and a short root `CLAUDE.md`. Task 1 runs outside the process (nothing exists yet); Tasks 2–4 are each one Sprint 0 issue and one PR.

**Tech Stack:** `gh` CLI (logged in as `kh4n9373`), GitHub Actions, gitleaks, uv + Python 3.13, Postgres 17, Node 24 + npm workspaces.

**Spec:** `docs/specs/2026-12-13-dev-process-design.md` (glossary `docs/process/CONTEXT.md`, roles `CEO/multiagent.md`)

## Global Constraints

- Repo: `kh4n9373/IELTS_conquer`, public, default branch `main`. Repo root = `/Users/khangtuan/npa_english_website`; backend in `DEV/backend`, frontend workspace in `DEV/` (`npm run typecheck|build`).
- Labels exactly: type `feature`, `bug`, `chore`; state `needs-triage`, `needs-design`, `ready`, `in-progress`, `in-review`, `blocked`.
- Milestone title `Sprint 0`, due 2026-12-20, goal: "PR S12/S7/S15 đi trọn vòng issue → Builder → Reviewer → Preview → CEO merge".
- Branch name `issue/<number>-<slug>`. One issue = one PR. Squash merge only, by the CEO only. Agents never merge.
- Language: docs, issue titles and the "Tóm tắt cho CEO" opening of every PR body in Vietnamese; code, commits and technical sections in English.
- No `Co-Authored-By: Claude` or "Generated with Claude Code" lines in any commit, tag, PR or issue (user rule, overrides the harness default).
- Never commit: `BA/PILOT_EXAM_KEY.md`, `DEV/exam/`, `.env*` (except `.env.example`), real student data, secrets. Agents never edit `CEO/`.
- Max 2 REQUEST_CHANGES rounds per PR, then ESCALATE. Severity scale P0–P3 as in `docs/process/CONTEXT.md`.
- Only one Builder runs at a time. No agents on Actions, no hosted preview, no browser e2e in PR CI.

## Review Focus

1. **gitleaks on full history flags existing fake credentials** (test passwords, `.env.example` placeholders): CI must be green on the first PR without disabling the scan — Task 2 Step 2 runs gitleaks on full history locally and allowlists only verified test fixtures by path.
2. **Parked S12/S7/S15 work lost while switching branches**: the 13 modified files + `0012_result_units.sql` must be committed and pushed on their issue branch before any other branch work — Task 1 Step 4 verifies `git status` is clean afterwards and the branch exists on origin.
3. **CEO locked out by branch protection before CI exists**: required check names must match job names that have already run once on a PR — Task 2 applies protection only after the CI PR is merged and checks `gh api …/protection` reports `backend`, `frontend`, `secrets`.
4. **Doc moves break links** (`DEV/docs/...`, `docs/superpowers/...` referenced from other docs and memory): Task 3 Step 3 greps for the old paths and expects zero hits outside `docs/plans` history notes.
5. **BA/ committed with sensitive content** (answer key, student names, tokens): Task 3 Step 1 reads every BA/ file and runs gitleaks before `git add BA/`.

---

### Task 1: Bootstrap (outside the process)

The CEO approves this direct-to-`main` commit once, because the process does not exist yet.

**Files:**
- Create: `.gitignore` (root): `BA/PILOT_EXAM_KEY.md`, `.superpowers/`, `.DS_Store`
- Create: `.claude/agents/researcher.md`, `architect.md`, `builder.md`, `reviewer.md`
- Create: `.claude/commands/status.md`, `sprint-plan.md`, `build.md`, `sprint-close.md`
- Create: `.github/ISSUE_TEMPLATE/issue.md`, `.github/pull_request_template.md`
- Create: `CLAUDE.md` (stub: Orchestrator rules + pointers; Task 3 completes it)
- Add to git: `docs/process/CONTEXT.md`, `docs/specs/2026-12-13-dev-process-design.md`, this plan

**Interfaces:**
- Produces: labels and milestone `Sprint 0`; issues #A (CI + branch protection), #B (tài liệu), #C (S12/S7/S15) — record their numbers in this plan's checklist; branch `issue/<C>-s12-s7-s15-results` pushed with the parked work; commands `/status`, `/sprint-plan`, `/build <issue>`, `/sprint-close`; agent names `researcher`, `architect`, `builder`, `reviewer`.

- [ ] **Step 1: Create labels and milestone**

`gh label create <name> --color <hex> --description <vi text> --force` for the 9 labels (`--force` makes it rerunnable). Milestone: `gh api repos/kh4n9373/IELTS_conquer/milestones -f title="Sprint 0" -f due_on=2026-12-20T23:59:59Z -f description="<goal>"`.
Verify: `gh label list --limit 50` shows all 9; `gh api repos/kh4n9373/IELTS_conquer/milestones --jq '.[].title'` prints `Sprint 0`.

- [ ] **Step 2: Write templates**

Issue template sections (Vietnamese headings): `Mục tiêu`, `Acceptance Criteria` (checkbox list, each an edge case that needs a test), `Tech Spec`, `Bị chặn bởi` (#n or "không"), `Cần design?`. PR template: `## Tóm tắt cho CEO` (≤5 lines, Vietnamese), `Closes #n`, `## Technical notes`, `## Test plan`, `## Preview` (filled by Orchestrator after APPROVE: URL, sample account, 3–5 steps).

- [ ] **Step 3: Write agents and commands**

Agent files use frontmatter `name`, `description`, `tools`, and a body taken from `CEO/multiagent.md` + spec decisions:
- `researcher`: tools Read, Grep, Glob, Bash (read-only commands), WebFetch, WebSearch. Returns conclusions with `file:line` / URL.
- `architect`: no Edit/Write on code; writes issue bodies via `gh issue create/edit` using the issue template; proposes Sprint backlog as a list for CEO approval.
- `builder`: two modes. UI Mode → canvas for CEO approval, no code while `needs-design`. Core Mode → branch `issue/<n>-<slug>`, TDD from AC, never delete/loosen AC tests, run `uv run pytest`, `uv run ruff check .`, `uv run mypy`, `npm run typecheck`, `npm run build` before `gh pr create`; on quota exhaustion push branch + handoff comment (`## Bàn giao`: done / next / blockers) on the issue.
- `reviewer`: fresh context, never edits code; reruns the five checks; posts `gh pr comment` with first line `Kết luận: APPROVE|REQUEST_CHANGES|ESCALATE`, then findings as `P0–P3 · file:line · problem · expected`, grouped by the 3 axes; ESCALATE on round 3.

Commands (each a short prompt for the Orchestrator):
- `/status`: ≤10 lines from `gh api` milestones, `gh pr list`, `gh issue list --label needs-design|blocked|in-progress`, issues with a `## Bàn giao` comment and an open branch.
- `/sprint-plan`: dispatch `researcher` then `architect`; show backlog; only after CEO "duyệt" create milestone + issues.
- `/build <issue>`: refuse if issue has `needs-design` or open blockers or another `in-progress` issue exists; label `in-progress` → dispatch `builder` → label `in-review` → dispatch `reviewer` (loop ≤2) → on APPROVE start Preview (`docker compose up -d db`, `uv run npa-migrate`, `uv run npa-api`, `npm run dev:web`) and post the Preview section on the PR.
- `/sprint-close`: run e2e (`uv run pytest -o addopts='' -m e2e tests/e2e`), write retro to `docs/process/retros/sprint-<n>.md` (Vietnamese: trôi / vướng / sửa quy trình), update `docs/process/STATUS.md`, move open issues to next milestone, close milestone, then `/sprint-plan`.

`CLAUDE.md` stub: Orchestrator rules (never writes code/canvas itself, one Builder at a time, P0 on `main` → tell CEO now, side work → `needs-triage` issue) and pointers to the spec, CONTEXT.md, CEO/.

- [ ] **Step 4: Create the three Sprint 0 issues and park the S12 work**

Create issues A, B, C with the template, labels (`chore`/`chore`/`feature` + `ready`), milestone `Sprint 0`; C's body lists S7, S12, S15 from `BA/MVP_PLAN.md` §5 as AC and notes "UI duyệt thẳng trên Preview" (spec Sprint 0 step 4). Then:
```bash
git switch -c issue/<C>-s12-s7-s15-results
git add DEV/.gitignore DEV/backend DEV/frontend   # the 13 files + 0012_result_units.sql only
git commit -m "feat: per-unit results and assignment statistics (S7, S12, S15)"
git push -u origin issue/<C>-s12-s7-s15-results
git switch main
```
Verify: `git status --short` lists only untracked `BA/ CEO/ docs/ .claude/ .github/ CLAUDE.md .gitignore`; `git ls-remote origin 'issue/*'` shows the branch.

- [ ] **Step 5: Commit bootstrap to main**

```bash
git add .gitignore CLAUDE.md .claude .github docs/process/CONTEXT.md docs/specs/2026-12-13-dev-process-design.md docs/plans/2026-12-13-sprint0-bootstrap.md
git commit -m "chore: bootstrap sprint process (agents, commands, templates)"
git push origin main
```
Verify: `/status` runs and reports Sprint 0 with 3 open issues.

---

### Task 2: Issue A — CI + branch protection

**Files:**
- Create: `.github/workflows/ci.yml`
- Create (only if Step 2 needs it): `.gitleaks.toml`

**Interfaces:**
- Produces: required check names `backend`, `frontend`, `secrets` (job ids = check names). Task 4 relies on them being green.

- [ ] **Step 1: Write `ci.yml`**

Triggers: `pull_request`, `push` to `main`. Jobs:
- `backend`: `ubuntu-latest`; service `postgres:17-alpine` with `POSTGRES_USER=npa_owner`, `POSTGRES_HOST_AUTH_METHOD=trust`, ports `54329:5432`, `pg_isready` health check; env `TEST_DATABASE_URL=postgres://npa_owner@127.0.0.1:54329/postgres`; `astral-sh/setup-uv` + Python 3.13; in `DEV/backend`: `uv sync --locked`, `uv run ruff check .`, `uv run mypy`, `uv run pytest`.
- `frontend`: `actions/setup-node` Node 24 with npm cache on `DEV/package-lock.json`; in `DEV`: `npm ci`, `npm run typecheck`, `npm run build`.
- `secrets`: checkout `fetch-depth: 0`, `gitleaks/gitleaks-action@v2` (`GITHUB_TOKEN` env).

- [ ] **Step 2: Run gitleaks on full history locally**

Run: `brew install gitleaks && gitleaks git . --redact -v` (repo root).
Expected: no leaks. If hits are fake test credentials, read each, then add a `.gitleaks.toml` with `[extend] useDefault = true` and an `[allowlist] paths` entry per verified file. A real secret is P0: stop, tell the CEO (rotation needed; history rewrite is the CEO's call).

- [ ] **Step 3: Open PR via `/build <A>`, get CI green**

Expected: `gh pr checks <pr>` shows `backend`, `frontend`, `secrets` all pass. Reviewer → Preview section says "không có UI; xác minh bằng tab Checks" → CEO squash-merges.

- [ ] **Step 4: Apply repo settings and branch protection (after merge)**

```bash
gh repo edit kh4n9373/IELTS_conquer --enable-squash-merge --enable-merge-commit=false --enable-rebase-merge=false --delete-branch-on-merge
gh api -X PUT repos/kh4n9373/IELTS_conquer/branches/main/protection --input - <<'JSON'
{"required_status_checks":{"strict":false,"contexts":["backend","frontend","secrets"]},
 "enforce_admins":true,
 "required_pull_request_reviews":{"required_approving_review_count":0},
 "restrictions":null,"allow_force_pushes":false,"allow_deletions":false}
JSON
```
Verify: `gh api repos/kh4n9373/IELTS_conquer/branches/main/protection --jq '.required_status_checks.contexts, .allow_force_pushes.enabled'` prints the three names and `false`. Close issue A with a comment quoting that output.

---

### Task 3: Issue B — Tài liệu

**Files:**
- Modify: `CLAUDE.md` (final: pointers + Orchestrator rules, ≤40 lines)
- Create: `docs/process/PROCESS.md` (Vietnamese, for the CEO: roles, flow, labels, severity, what CEO does at each step)
- Create: `docs/process/CODING_STANDARDS.md` (backend Python only; UI needs approved canvas before code; no Claude attribution lines; TDD from AC; ruff/mypy strict; RLS tests for tenant data; public-repo P0 list)
- Create: `docs/process/STATUS.md` (table M0–M6 from `BA/MVP_PLAN.md` §4: mốc, nội dung, trạng thái, sprint/PR)
- Move: `DEV/docs/specs/*` → `docs/specs/`, `DEV/docs/plans/*` → `docs/plans/`, `DEV/docs/adr/` → `docs/adr/`, `docs/superpowers/{specs,plans}/*` → `docs/{specs,plans}/` (`git mv`)
- Add to git: `BA/` (minus the ignored key), `CEO/`

- [ ] **Step 1: Vet BA/ and CEO/ before adding**

Read every file under `BA/` and `CEO/`; run `gitleaks dir BA CEO --redact`. Expected: no secrets, no answer key content, no real student names/emails. Anything found → leave that file out and add it to root `.gitignore`, note it in the PR. (The spec mentions a PM folder; none exists — say so in the PR.)

- [ ] **Step 2: Move docs and write the four process docs**

Content of PROCESS.md and CODING_STANDARDS.md comes from the spec's "Quyết định của CEO" table and memory rules; do not copy CEO/ text, link to it.

- [ ] **Step 3: Fix references**

Run: `grep -rn "DEV/docs/\(specs\|plans\|adr\)\|docs/superpowers" --include=*.md . | grep -v node_modules`
Expected: no hits (keep `DEV/docs/ARCHITECTURE.md`, `DESIGN.md`, `BA_QUESTIONS.md` where they are). Also update `.claude/agents/*.md` and `.claude/commands/*.md` to point at `docs/process/CODING_STANDARDS.md`.

- [ ] **Step 4: PR through `/build <B>`**

Expected: CI green, Reviewer APPROVE, Preview = "đọc PROCESS.md trên GitHub", CEO merges. After merge, update memory: the rules now live in `docs/process/CODING_STANDARDS.md`.

---

### Task 4: Issue C — S12/S7/S15 through the full loop

**Files:** already on branch `issue/<C>-s12-s7-s15-results` (Task 1 Step 4): `npa_api/grading/{release,stats}.py`, `npa_api/routes/assignments.py`, `npa_api/migrations/0012_result_units.sql`, `tests/test_{assignment_stats,release_results}.py`, frontend `lib/exam-api.ts`, `locales/{en,vi}.ts`, `pages/assignments/stats.{tsx,css}`, `pages/exam/result.tsx`, `styles/result.css`.

**Interfaces:**
- Consumes: CI checks from Task 2 (rebase on `main` first so the workflow runs), Reviewer format from Task 1.

- [ ] **Step 1: Rebase and open PR**

`git rebase origin/main`, then Builder (Core Mode) checks each AC (S7: a question type with 3 questions shows count + "chưa đủ dữ liệu"; S12: 4 groups Matching 20 / Completion 10 / Multiple Choice 6 / TFNG 4 with x/y; S15: per-passage score with main/secondary Unit, no per-Unit accuracy) has a test, adds any missing one, opens PR with "Tóm tắt cho CEO".
Expected: `gh pr checks` all green.

- [ ] **Step 2: Reviewer**

Dispatch `reviewer`. Note: the UI was coded without a canvas (P1 under the standards); per the spec, the CEO approves it directly on Preview, so the Reviewer records it as "UI chờ CEO duyệt trên Preview" rather than blocking. Loop ≤2 rounds.

- [ ] **Step 3: Preview**

Orchestrator runs the branch locally (db, `npa-migrate` applies 0012, API, web) and posts on the PR: `http://localhost:5173`, a teacher and a student account from the local dev DB that already have a released pilot attempt, and steps: open assignment stats (S12, S7), open a student result (S15), switch VI/EN.
Expected: CEO tries it, comments approval of the UI on the PR, then squash-merges.

- [ ] **Step 4: Close Sprint 0**

Run `/sprint-close` (e2e, retro, STATUS.md M4 row → "đang làm: S7, S12, S15 xong"), then `/sprint-plan` for Sprint 1 (M4: S6 + RDG) and wait for CEO approval.
