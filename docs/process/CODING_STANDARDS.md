# Chuẩn code

Reviewer chấm PR theo tài liệu này. Mức lỗi P0–P3 theo `docs/process/CONTEXT.md`. Phần lớn quy tắc đã được CI chặn (`.github/workflows/ci.yml`); phần còn lại Reviewer kiểm.

## Ngôn ngữ và công nghệ

- Backend, worker, chấm điểm, dịch vụ AI, CLI và test: **Python** (`DEV/backend`, FastAPI). Không thêm code backend bằng ngôn ngữ khác.
- Giao diện: React + TypeScript trong `DEV/frontend`.
- Code, commit, phần kỹ thuật của PR: tiếng Anh. Tài liệu, tiêu đề issue, "Tóm tắt cho CEO": tiếng Việt.

## Giao diện

- Issue có UI mới mang nhãn `needs-design`. Không code UI trước khi CEO duyệt canvas (Builder UI Mode). PR có UI chưa duyệt là **P1**.
- Theo phong cách PANXG đã duyệt; canvas đã duyệt là chuẩn để so.

## Test

- TDD theo Acceptance Criteria: mỗi AC có ít nhất một test, viết test trước rồi mới code.
- Không xóa hoặc nới lỏng test ứng với AC. Reviewer đối chiếu từng AC với tên test.
- Hành vi mới không có test là **P1**.
- Dữ liệu theo giáo viên/học viên nằm sau RLS: bảng mới hoặc truy vấn mới chạm dữ liệu đó phải có test chứng minh người khác không đọc/ghi được (xem `DEV/backend/tests/test_exam_rls.py`).

## Kiểm tra bắt buộc

Phải xanh trước khi mở PR và trên CI:

```
cd DEV/backend && uv run pytest && uv run ruff check . && uv run mypy
cd DEV && npm run typecheck && npm run build
```

- `ruff` và `mypy --strict` theo `DEV/backend/pyproject.toml`. Không tắt luật hay thêm `# type: ignore` / `# noqa` khi không có lý do ghi ngay cạnh.
- CI đỏ là **P0**.

## Git và PR

- Nhánh `issue/<số>-<slug>`, một issue một PR, CEO squash merge.
- Commit kiểu conventional (`feat:`, `fix:`, `docs:`, `chore:`, `test:`).
- **Không** có dòng `Co-Authored-By: Claude` hay "Generated with Claude Code" trong commit, PR, issue, tag.
- PR theo `.github/pull_request_template.md`, có `Closes #<số>`.

## P0 của repo public

Repo công khai. Các thứ sau lên repo (kể cả trong lịch sử commit) là **P0**:

- Secret: khóa API, mật khẩu, token, `.env`.
- Đáp án đề thật: `BA/PILOT_EXAM_KEY.md`, thư mục `DEV/exam/`.
- Dữ liệu học viên thật: tên, email, bài làm, điểm.

Ngoài ra là P0: lộ dữ liệu giữa giáo viên/học viên, mất bài đã lưu, sai điểm, migration làm hỏng dữ liệu. CI quét secret bằng gitleaks.
