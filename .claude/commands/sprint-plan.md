---
description: Đề xuất Sprint mới + backlog, chờ CEO duyệt rồi tạo milestone và issue
argument-hint: "[mục tiêu hoặc mốc, ví dụ M4]"
---

Goal hint: $ARGUMENTS

1. Read `docs/process/STATUS.md`, `BA/MVP_PLAN.md` and open `needs-triage` issues.
2. Dispatch the `researcher` agent for what the code already has toward the goal (cited).
3. Dispatch the `architect` agent with that report: propose Sprint name, goal (acceptance scenarios), deadline = today + 7 days, and the backlog (title, type, blockers, needs-design). It must not create anything yet.
4. Show the CEO the proposal in Vietnamese and stop. Ask: "Duyệt Sprint này?"
5. Only after the CEO approves (possibly with edits): create the milestone (`gh api repos/kh4n9373/IELTS_conquer/milestones -f title=... -f due_on=... -f description=...`) and dispatch `architect` to create each issue with full Spec, labels and milestone. Report the issue numbers.
