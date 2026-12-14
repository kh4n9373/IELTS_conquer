<!-- Tiêu đề PR: <type>(<scope>): #<n> <mô tả hành vi, tiếng Anh>, ví dụ: feat(stats): #3 per-unit results and assignment statistics -->

## Tóm tắt cho CEO

<!-- Tối đa 5 dòng, tiếng Việt: thay đổi gì, CEO cần thử gì, có rủi ro gì. -->

Closes #

## Rủi ro khi merge

**Door:** hai chiều
<!-- hai chiều: revert là xong, không để lại hậu quả dữ liệu.
     một chiều: khó quay lại (migration xoá/đổi dữ liệu, đổi API contract, đổi cơ chế đăng nhập/phân quyền): ghi rõ vì sao, CEO soi kỹ hơn. -->

**Phạm vi ảnh hưởng:** một module
<!-- Nếu có lỗi thì hỏng tới đâu: một màn hình / một module / toàn hệ thống. -->

## Technical notes

## Test plan

- [ ] `uv run pytest` / `uv run ruff check .` / `uv run mypy` (DEV/backend)
- [ ] `npm run typecheck` / `npm run build` (DEV)

## Preview

<!-- Orchestrator điền sau khi Reviewer APPROVE: link localhost, tài khoản mẫu, 3–5 bước thử. -->
