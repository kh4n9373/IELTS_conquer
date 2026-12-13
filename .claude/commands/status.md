---
description: Báo CEO tình trạng Sprint trong tối đa 10 dòng
---

Collect, read-only (repo `kh4n9373/IELTS_conquer`):

- Open milestone: `gh api repos/kh4n9373/IELTS_conquer/milestones --jq '.[] | select(.state=="open") | {title,due_on,open_issues,closed_issues,description}'`
- PRs: `gh pr list --json number,title,headRefName,statusCheckRollup,comments` — for each, the latest `Kết luận:` comment.
- `gh issue list --label needs-design`, `--label blocked`, `--label in-progress`, `--label needs-triage`
- Unfinished handoffs: open issues whose latest comment starts with `## Bàn giao`.
- `git status --short` on the local repo (uncommitted work is a risk: say so).

Reply in Vietnamese, at most 10 lines, in this order:
1. Sprint: tên, hạn, x/y issue xong, mục tiêu đạt chưa.
2. **Chờ CEO**: PR đã APPROVE chờ thử Preview + merge; issue chờ duyệt design; ESCALATE; việc `needs-triage` chờ xếp.
3. Đang làm / bị chặn / bàn giao dở.
4. One suggested next command (e.g. `/build 12`).
