# Quy trình phát triển

Dành cho CEO. Thuật ngữ: `docs/process/CONTEXT.md`. Lý do và các phương án đã cân nhắc: `docs/specs/2026-12-13-dev-process-design.md`. Vai trò agent đầy đủ: `CEO/multiagent.md`.

## Nguyên tắc

- GitHub là nơi duy nhất ghi tiến độ: **Sprint = Milestone**, **việc = Issue**, **code = PR**.
- Máy chặn những gì máy kiểm được: CI phải xanh, `main` chỉ nhận PR.
- Việc dở không bao giờ chỉ nằm trên máy: luôn có nhánh đã push và bình luận `## Bàn giao` trên issue.
- Chỉ CEO merge (squash).

## Vai trò

| Vai | Làm gì | Không làm gì |
|---|---|---|
| CEO | Duyệt Sprint backlog, duyệt canvas UI, thử Preview, merge | |
| Orchestrator | Phiên chính nói chuyện với CEO; điều phối agent; báo tình trạng | Không tự viết code hay dựng canvas; không merge |
| Researcher | Đọc code, tài liệu, web; trả kết luận ngắn có nguồn | Không sửa gì |
| Architect/BA | Đề xuất Sprint, viết Spec (Acceptance Criteria + Tech Spec) cho từng issue | Không code |
| Builder | Làm đúng một issue: UI Mode dựng canvas, Core Mode TDD rồi mở PR | Không merge; không xóa test của AC |
| Reviewer | Đọc PR bằng phiên mới, chạy lại kiểm tra, đăng kết luận | Không sửa code |

Mỗi lúc chỉ một Builder chạy.

## Luồng một Sprint

| Bước | Ai làm | CEO làm gì |
|---|---|---|
| 1. `/sprint-plan` | Researcher quét hiện trạng, Architect đề xuất mục tiêu, hạn 1 tuần và danh sách issue | **Duyệt** cả danh sách (có thể sửa). Chưa duyệt thì chưa tạo gì |
| 2. Tạo milestone và issue | Orchestrator, Architect | Không |
| 3. Issue có UI mới (`needs-design`) | Builder UI Mode dựng canvas | **Duyệt canvas**. Chưa duyệt thì không code |
| 4. `/build <số issue>` | Builder Core Mode: nhánh `issue/<số>-<slug>`, test theo AC, code, mở PR | Không |
| 5. Review | Chỉ PR có sửa backend (`DEV/backend`). Reviewer chạy lại test/lint/build, đăng APPROVE / REQUEST_CHANGES / ESCALATE. Tối đa 2 vòng sửa. PR chỉ sửa giao diện hoặc tài liệu: bỏ bước này, CI xanh là sang Preview | Chỉ khi ESCALATE: quyết định hướng đi |
| 6. Preview | Orchestrator chạy nhánh trên máy CEO, ghi link localhost, tài khoản mẫu và 3–5 bước thử vào PR | **Thử Preview**, rồi **squash merge** trên GitHub |
| 7. `/sprint-close` | Chạy e2e, viết retro (`docs/process/retros/`), cập nhật `docs/process/STATUS.md`, chuyển issue dở sang Sprint sau, đóng milestone | Duyệt Sprint tiếp theo (quay lại bước 1) |

Mỗi phiên bắt đầu bằng `/status`: tối đa 10 dòng, nói rõ việc gì đang chờ CEO.

## Nhãn

| Nhãn | Nghĩa |
|---|---|
| `feature`, `bug`, `chore` | Loại việc |
| `needs-triage` | Việc phát sinh, chưa xếp vào Sprint |
| `needs-design` | Có UI mới, chờ CEO duyệt canvas |
| `ready` | Đủ Spec, hết bị chặn, Builder làm được |
| `in-progress` | Builder đang làm |
| `in-review` | Đã có PR, đang review |
| `blocked` | Bị issue khác hoặc quyết định của CEO chặn |

## Mức độ lỗi

| Mức | Ví dụ | Hệ quả |
|---|---|---|
| P0 | Lộ dữ liệu, mất bài, sai điểm, CI đỏ, migration hỏng dữ liệu, đưa secret / đáp án đề thật / dữ liệu học viên thật lên repo | Chặn merge. Nếu đã ở `main`: báo CEO ngay |
| P1 | Sai so với issue, hành vi mới không có test, vi phạm quy tắc dự án (gồm UI chưa duyệt canvas) | Chặn merge |
| P2 | Khó bảo trì | Thành issue `needs-triage` |
| P3 | Góp ý nhỏ | Thành issue `needs-triage` |

Reviewer chỉ APPROVE khi không còn P0/P1. Chuẩn chấm: `docs/process/CODING_STANDARDS.md`.

## Việc phát sinh

Thuộc issue đang làm thì sửa luôn. Không thuộc thì thành issue `needs-triage`, không tự vào Sprint. P0 trên `main` thì báo CEO ngay.

## Hết hạn mức giữa chừng

Agent push nhánh dở và để bình luận `## Bàn giao` trên issue: Đã xong / Việc tiếp theo / Vướng. Phiên sau đọc bình luận đó để làm tiếp.

## Tài liệu ở đâu

| Nội dung | Nơi |
|---|---|
| Quyết định của CEO | `CEO/` (chỉ CEO sửa) |
| Yêu cầu sản phẩm, kế hoạch MVP | `BA/` |
| Thiết kế tính năng lớn | `docs/specs/` |
| Kế hoạch triển khai | `docs/plans/` |
| Từ điển sản phẩm | `CONTEXT.md` |
| Quyết định kiến trúc | `docs/adr/` |
| Quy trình, thuật ngữ, chuẩn code, tiến độ | `docs/process/` |
| Kiến trúc, design system của code | `DEV/docs/` |
