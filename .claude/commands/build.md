---
description: Đưa một issue đi Builder → Reviewer (chỉ backend) → Preview
argument-hint: "<số issue>"
---

Issue: #$ARGUMENTS. You are the Orchestrator: you dispatch, you do not write code yourself.

1. Gate (`gh issue view $ARGUMENTS`): refuse and tell the CEO why if the issue has `needs-design`, lists an open blocker, or another issue is `in-progress` (one Builder at a time). If it has `needs-design`, dispatch `builder` in UI Mode instead and bring the canvas link to the CEO.
2. `gh issue edit $ARGUMENTS --add-label in-progress --remove-label ready`. Dispatch the `builder` agent (fresh context) with only: the issue number and "Core Mode".
3. When it returns a PR: `gh issue edit $ARGUMENTS --add-label in-review --remove-label in-progress`. Wait for CI (`gh pr checks <pr> --watch`).
4. Frontend-only or docs-only PR (`gh pr diff <pr> --name-only` touches nothing under `DEV/backend/`): skip the Reviewer, go to step 5. Otherwise dispatch the `reviewer` agent (fresh context) with the PR number. REQUEST_CHANGES → dispatch `builder` again with the PR number and "fix the review"; then reviewer again. At most 2 rounds; ESCALATE → stop and ask the CEO.
5. APPROVE (or Reviewer skipped) → Preview on this machine, from the PR branch (`gh pr checkout <pr>`), in `DEV/`:
   - `docker compose --env-file .env up -d db`, `set -a; source .env; set +a`
   - `(cd backend && uv run npa-migrate)`, then run `(cd backend && uv run npa-api)` and `npm run dev:web` in the background.
   - Use existing local accounts that exercise the change; never put passwords for real people in the PR.
   - Edit the PR body's `## Preview` section: `http://localhost:5173`, which account role to use, 3–5 steps.
6. Tell the CEO in Vietnamese: PR link, Tóm tắt, Preview steps, "Thử xong thì squash merge trên GitHub." Never merge.
7. Budget running out at any point: make sure the branch is pushed and a `## Bàn giao` comment is on the issue.
