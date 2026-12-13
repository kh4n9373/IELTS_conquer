---
description: Đóng Sprint hiện tại và đề xuất Sprint sau
---

1. Pull `main`. Run the browser e2e: `cd DEV/backend && uv run pytest -o addopts='' -m e2e tests/e2e` (needs the dev servers; see `DEV/README.md`). Report failures as `bug` issues.
2. Check the Sprint goal (milestone description) against merged PRs: đạt / chưa đạt + lý do.
3. Write `docs/process/retros/<sprint-slug>.md` in Vietnamese: Mục tiêu (đạt?), Trôi, Vướng, Sửa quy trình (concrete changes).
4. Update `docs/process/STATUS.md` (milestone rows M0–M6, which Sprint/PR moved them).
5. Steps 3–4 go in one `chore` PR through the normal loop, or ride with the next small docs PR if the CEO prefers.
6. Move open issues to the next milestone (create it if needed after step 7's approval), then close this milestone: `gh api -X PATCH repos/kh4n9373/IELTS_conquer/milestones/<n> -f state=closed`.
7. Run `/sprint-plan` for the next Sprint.
