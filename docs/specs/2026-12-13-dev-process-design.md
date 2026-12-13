# Thiết kế quy trình phát triển (Sprint 0)

Ngày: 2026-12-13. Thuật ngữ theo `docs/process/CONTEXT.md`. Đặc tả agent theo `CEO/multiagent.md`.

## Vì sao

Dự án chạy theo cảm tính: commit thẳng `main`, không CI, không nơi nào cho biết tiến độ, quy tắc nằm trong trí nhớ của agent nên bị bỏ qua khi vội (UI S12 làm không qua canvas; 13 file nằm chưa commit 5 ngày). CEO muốn chỉ làm CEO: duyệt mục tiêu, duyệt issue, duyệt UI, thử preview, bấm merge. Phần còn lại do agent vận hành, theo quy trình có tài liệu.

## Mục tiêu

- GitHub là nguồn sự thật duy nhất về tiến độ: Sprint = Milestone, việc = Issue, code = PR.
- Máy chặn những gì máy kiểm được: CI và branch protection, không dựa vào trí nhớ của agent.
- Mỗi phiên mở bằng `/status`: CEO biết trong 10 dòng việc gì đang chờ mình.
- Công việc dở dang không bao giờ chỉ nằm trên máy: luôn có nhánh đã push và bình luận bàn giao.

## Không làm

- Không cài plugin "đội dev" bên ngoài (Squid, cdt…): chúng không khớp Milestone/Issue/PR và đè lên skill đang dùng. Chỉ tham khảo.
- Không chạy agent trên GitHub Actions, không deploy preview lên host. Xét lại sau pilot.
- Không chạy nhiều Builder song song.
- Không e2e trình duyệt trong CI của mỗi PR.

## Phản mục tiêu

Quy trình nặng đến mức bị bỏ qua. Mỗi bước phải có lý do; việc nhỏ vẫn đi đủ issue → PR nhưng issue được phép ngắn.

## Các cách đã cân nhắc

1. **GitHub thuần (đã chọn)**: Milestone, Issue + nhãn, Actions CI, branch protection, lệnh trong repo. Đủ dùng, ít phụ thuộc.
2. GitHub Projects (board, iteration): đẹp hơn nhưng API rườm rà, automation dễ gãy. Không đáng cho 1 CEO + agent.
3. File markdown trong repo: không có PR review thật và CI chặn merge. Đi ngược mục tiêu.

## Quyết định của CEO

| # | Quyết định |
|---|---|
| Sprint | Mục tiêu (tập kịch bản nghiệm thu) + hạn 1 tuần. Đạt thì đóng; hết hạn thì ghi lý do. |
| Sprint backlog | Architect/BA đề xuất, CEO duyệt cả danh sách trước khi làm. |
| Issue | Lát dọc, một issue một PR, ghi issue chặn nó. Spec (Acceptance Criteria + Tech Spec) nằm trong nội dung issue; tính năng lớn có thêm file `docs/specs/`. |
| Việc phát sinh | Sửa luôn nếu thuộc phần đang làm; còn lại thành issue `needs-triage`, không tự vào Sprint; P0 trên `main` báo CEO ngay. |
| Agent | 5 vai theo `CEO/multiagent.md`, chạy trên máy CEO trong Claude Code, mỗi lúc một Builder. |
| UI | Issue có UI mới mang `needs-design`, không được code tới khi CEO duyệt canvas (Builder UI Mode). PR có UI chưa duyệt là P1. |
| Review | Reviewer phiên mới, 3 trục (chuẩn code, Tech Spec, test phủ AC), chạy lại test/lint/build, đăng APPROVE / REQUEST_CHANGES / ESCALATE trên PR. Tối đa 2 vòng sửa. |
| Mức độ lỗi | P0–P3 như glossary. Không còn P0/P1 mới APPROVE. P2/P3 thành issue. |
| Preview | Sau APPROVE, Orchestrator chạy nhánh trên máy CEO, đưa link localhost, tài khoản mẫu và 3–5 bước thử. |
| Merge | Chỉ CEO, squash merge. |
| Đóng Sprint | Chạy e2e, viết retro, cập nhật bảng tiến độ, chuyển issue dở sang Sprint sau, đóng milestone, đề xuất Sprint mới cho CEO duyệt. |
| Hết hạn mức | Push nhánh dở + bình luận bàn giao trên issue. |
| Ngôn ngữ | Tài liệu, tiêu đề issue và "Tóm tắt cho CEO" đầu PR: tiếng Việt. Code, commit, phần kỹ thuật: tiếng Anh. |
| Tài liệu | `BA/` (trừ `PILOT_EXAM_KEY.md`) và `CEO/` (gồm `idea.md`, `multiagent.md`) vào git. CEO chỉ sửa quyết định trong `CEO/`; agent không sửa `CEO/`. |
| Repo public | Thêm vào P0: secret, đáp án đề thật, dữ liệu học viên thật. CI quét secret. |

## Thiết kế

**Nhãn GitHub**: loại `feature`, `bug`, `chore`; trạng thái `needs-triage`, `needs-design`, `ready`, `in-progress`, `in-review`, `blocked`.

**CI (GitHub Actions, mỗi PR và push `main`)**: backend pytest với Postgres service (cổng và user khớp `TEST_DATABASE_URL`), ruff, mypy; frontend typecheck + build; quét secret.

**Branch protection `main`**: bắt PR, bắt CI xanh, cấm force push. Không bắt approval (tài khoản không tự approve được).

**Agent** (`.claude/agents/`): `researcher`, `architect`, `builder`, `reviewer`. Orchestrator là phiên chính, luật của nó nằm trong `CLAUDE.md`.

**Lệnh** (`.claude/skills/` hoặc `.claude/commands/`):
- `/status`: tình trạng Sprint, PR chờ merge, issue chờ design, việc bị chặn, bàn giao dở.
- `/sprint-plan`: Architect/BA đề xuất Sprint + backlog, chờ CEO duyệt, rồi tạo milestone và issue.
- `/build <issue>`: Builder làm issue trên nhánh `issue/<số>-<slug>`, mở PR, gọi Reviewer, vòng sửa, rồi chuẩn bị Preview.
- `/sprint-close`: các bước đóng Sprint ở trên.

**Tài liệu**:
- `CLAUDE.md` ở gốc: ngắn, chỉ trỏ đường (quy trình, glossary, CEO/, chuẩn code) và luật Orchestrator.
- `docs/process/PROCESS.md`: quy trình đầy đủ bằng tiếng Việt cho CEO đọc.
- `docs/process/CODING_STANDARDS.md`: chuẩn Reviewer áp dụng; chuyển các quy tắc đang nằm trong memory (backend Python, canvas trước UI, không dòng ghi công Claude trong commit/PR) vào đây hoặc vào CI.
- Gom specs, plans, adr đang nằm rải rác (trong `DEV/docs/` và thư mục superpowers cũ) về `docs/{specs,plans,adr}`.
- `docs/process/STATUS.md`: bảng tiến độ theo mốc M0–M6, cập nhật khi đóng Sprint.

## Sprint 0: "Quy trình" (hạn 2026-12-20)

Mục tiêu: PR S12/S7/S15 đang dở đi trọn vòng issue → Builder → Reviewer → Preview → CEO merge.

Thứ tự (bước 1 làm trước, ngoài quy trình, vì chưa có gì để dùng):
1. CEO cài và đăng nhập `gh`. Orchestrator tạo nhãn, milestone Sprint 0, các agent và lệnh.
2. Issue: CI + branch protection.
3. Issue: tài liệu (CLAUDE.md, PROCESS.md, CODING_STANDARDS.md, gom docs, BA/CEO/PM vào git, STATUS.md).
4. Issue: S12/S7/S15 (code đã có, chạy qua Reviewer và Preview; UI của nó cần CEO duyệt canvas hoặc duyệt thẳng trên Preview).
5. `/sprint-close` Sprint 0, `/sprint-plan` Sprint 1 (M4: S6 + RDG).

## Để lại cho người làm

Tên file lệnh, định dạng bình luận review và bàn giao, mẫu issue/PR, cách dựng dữ liệu mẫu cho Preview. Theo các quyết định trên.
