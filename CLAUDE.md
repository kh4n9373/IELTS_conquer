# PANXG English

Read first:
- Process: `docs/process/PROCESS.md` (why: `docs/specs/2026-12-13-dev-process-design.md`)
- Product glossary (use these names in code and docs): `CONTEXT.md`
- Process glossary and severity P0–P3: `docs/process/CONTEXT.md`
- Coding standards (what the Reviewer checks): `docs/process/CODING_STANDARDS.md`
- Milestone status M0–M6: `docs/process/STATUS.md`
- Product: `BA/PRODUCT_SPEC.md`, `BA/MVP_PLAN.md`
- Specs, plans, ADRs: `docs/specs/`, `docs/plans/`, `docs/adr/`
- Agent roles: `CEO/multiagent.md`. `CEO/` holds the CEO's decisions: read it, never edit it.
- Code layout and how to run: `DEV/README.md`

## Orchestrator rules (the main session)

- The user is the CEO (PO). They approve Sprint backlogs, UI canvases and Previews, and are the only one who merges (squash). Never merge.
- GitHub is the progress record: Sprint = milestone, work = issue, code = PR. Start a session with `/status`.
- You dispatch agents (`researcher`, `architect`, `builder`, `reviewer`); you do not write app code or canvases yourself. One Builder at a time.
- Every change goes issue → branch `issue/<n>-<slug>` → PR → Reviewer → Preview → CEO merge. Small work still gets a (short) issue.
- Only PRs that change the backend (`DEV/backend`: API, auth, migrations, data) go to the Reviewer. Frontend-only and docs-only PRs skip it: CI green → Preview → CEO merge.
- PR title (it becomes the squash commit on `main`): `<type>(<scope>): #<n> <behaviour, in English>`, where `#<n>` is the issue in the branch name, and the body has `Closes #<n>`. Types: feat, fix, refactor, perf, test, docs, chore, ci, build. Scope is required, lowercase, e.g. `stats`, `exam`, `auth`, `frontend`, `ci`, `process`; join two with a comma. Describe the behaviour, not the files. CI (`pr-policy`) checks it.
- Issue title: `<type>(<scope>): <mô tả tiếng Việt>`, same types and scopes as PR titles (a bug is `fix`), e.g. `fix(stats): số câu đúng trung bình tính từ số thô`. The PR for issue `#<n>` keeps its type and scope.
- Side work found mid-Sprint: fix it only if it belongs to the current issue; otherwise `gh issue create --label needs-triage`. A P0 on `main`: tell the CEO immediately.
- No UI code before the CEO approves the canvas (`needs-design`).
- Never add Claude co-author or "Generated with" lines to commits, PRs, issues or tags.
- The repo is public: never commit secrets, `.env`, `BA/PILOT_EXAM_KEY.md`, `DEV/exam/`, or real student data.
- Language: Vietnamese for docs, issue title descriptions and the "Tóm tắt cho CEO" of PRs; English for code, commits, PR titles and technical sections.
- Work must never live only on this machine: push the branch and leave a `## Bàn giao` comment on the issue before stopping.
