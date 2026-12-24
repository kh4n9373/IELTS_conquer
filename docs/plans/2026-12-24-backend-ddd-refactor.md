# Plan: refactor backend theo DDD và Clean Architecture

CEO duyệt ngày 2026-12-24, theo mọi đề xuất ở mục "Cần bạn chốt". Sprint 2: #102–#106 (bước 1–5).

**Kết quả:** luật nghiệp vụ nằm trong Python thuần, không dính FastAPI hay SQL. API, database và điểm số giữ nguyên. Làm qua 11 PR nhỏ, dừng sau PR nào `main` cũng chạy được.

## Hiện trạng (đã đọc code, `main` đang xanh: 881 test, ruff, mypy)

- Khoảng 2/3 lệnh SQL (136/202) nằm ngay trong `routes/`. Một hàm route vừa nhận HTTP, vừa kiểm luật, vừa ghi DB. Nặng nhất: `test_keys.py`, `assignments.py`, `attempts.py`.
- Luật bị lặp: 30 giây ân hạn được tính ở 5 file; "đáp án đã duyệt mới nhất" và "xếp hàng viết giải thích" được viết lại ở nhiều nơi.
- Phụ thuộc ngược: `exams/` và `grading/settle.py` import tầng HTTP. `grading` ↔ `explain` và `ocr` ↔ `explain` import vòng.
- `ARCHITECTURE.md` nói code thi và chấm bị lint cấm import phần AI. Thực tế không có lint đó, và `grading/release.py`, `grading/stats.py` đang import `explain`.
- Tên gây hiểu nhầm: `draft_version()` trả về cả bản đã duyệt; `settle` vừa là chốt bài vừa là kết thúc job; `Item` và `Question` mỗi tên chỉ nhiều thứ.

## Kiến trúc đích

Chia theo ngữ cảnh nghiệp vụ trước, chia tầng bên trong:

```text
npa_api/
  shared/      Identity, DomainError, Clock, UnitOfWork, dạng câu hỏi, chuẩn hóa đáp án
  grading/     [lõi] luật chấm, band. Thuần, không I/O
  authoring/   [lõi] Đề, cấu trúc, file, Bảng đáp án, quét OCR, publish
  delivery/    [lõi] Bài giao, Lượt làm, chốt bài, chấm lại, chính sách công bố
  review/      kết quả, nhận xét, nguyên nhân lỗi, thống kê
  tutoring/    giải thích AI, chat
  classroom/   lớp, thành viên, lời mời
  identity/    đăng nhập, hồ sơ, đồng ý, quản trị giáo viên
  bootstrap.py, worker.py    nơi duy nhất nối các phần cụ thể với nhau
```

- Mỗi ngữ cảnh có `domain/` (luật), `application/` (mỗi thao tác một use case, cùng các port), `infrastructure/` (Postgres, S3, LLM), `api/` (route mỏng). Tầng nào không cần thì không tạo.
- **Chiều phụ thuộc:** `api` và `infrastructure` → `application` → `domain`. Ngữ cảnh thi và chấm không được import `tutoring`; chúng gọi qua port.
- **Aggregate:** `Test`, `AnswerKey` (gồm các phiên bản), `Assignment`, `Attempt`, `Classroom`. Tham chiếu nhau bằng ID.
- **Đọc và ghi tách nhẹ:** thao tác ghi đi qua domain; màn danh sách và thống kê dùng câu SQL đọc riêng, không dựng aggregate.
- **Lỗi:** domain ném `DomainError(code)`; một bảng duy nhất đổi sang HTTP status, giữ nguyên mã hiện tại.
- **Chặn bằng máy:** `tests/test_architecture.py` đọc import và làm CI đỏ khi sai chiều. File cũ nằm trong danh sách miễn trừ, danh sách này chỉ được ngắn đi.
- **Không thêm:** ORM, event bus, thư viện DI, microservice.

## Không được thay đổi

- 74 API: đường dẫn, JSON, mã lỗi, quyền. Frontend không sửa dòng nào. Không có migration.
- RLS và vai trò DB theo từng giao dịch; thứ tự khóa (`tests` trước, job sau); sửa đáp án lấy kết nối thứ hai trước khi khóa.
- Test chỉ được đổi đường dẫn import và chỗ monkeypatch. Đổi một assertion là P1.
- Lệnh `npa-api`, `npa-worker`, `npa-migrate`, `npa-create-admin`.

## Các bước (mỗi bước một issue, một PR)

1. **Nền:** ADR, từ điển thuật ngữ sản phẩm, test kiến trúc, `shared/`.
2. **`grading` thuần:** chuyển luật chấm và chuẩn hóa đáp án, cắt vòng với `explain`.
3. **Bài giao (`delivery`):** lát mẫu đầy đủ 4 tầng. **Bạn xem kỹ PR này;** không ưng thì sửa khuôn trước khi nhân ra.
4. **Lượt làm:** vào thi, lưu, nộp, tự chốt. Rủi ro cao nhất (mất bài, sai điểm), nên đi một mình.
5. **`review`:** kết quả, công bố, nhận xét, nguyên nhân, thống kê.
6. **Đề (`authoring`):** tạo, cấu trúc, file, import JSON, publish.
7. **Bảng đáp án:** nhập, duyệt, sửa đáp án và chấm lại.
8. **OCR và `worker.py`:** tách worker chung, cắt vòng `ocr` ↔ `explain`.
9. **`tutoring`:** giải thích và chat.
10. **`identity` và `classroom`.**
11. **Dọn:** xóa `routes/`, `core/`, danh sách miễn trừ về rỗng, cập nhật `ARCHITECTURE.md` và README.

**Mỗi PR:** đo độ phủ phần sắp chuyển và bù test cho nhánh còn trống trước → chuyển code → thêm unit test cho luật vừa tách → xóa file cũ ngay trong PR → pytest, ruff, mypy xanh → Reviewer → Preview → bạn merge. PR 4, 5, 7 chạy thêm e2e và so với kết quả e2e trên `main`.

## Quyết định của CEO (đã duyệt theo đề xuất)

1. **Luật nằm trong hàm SQL** (`attempt_start`, `attempt_save`...: giờ mở, số lượt, hạn nộp). Đề xuất: **giữ trong SQL**, bọc sau port và ghi ADR. Đó cũng là lớp chặn học viên đọc đáp án; chuyển sang Python cần migration và nới quyền DB. Đổi lại, `Attempt` sẽ không thuần DDD 100%.
2. **Độ sâu.** Đề xuất: mô hình đầy đủ cho phần lõi; `identity`, `classroom` chỉ tách tầng vì gần như CRUD. Làm đều tay sẽ thêm nhiều code mà không thêm luật nào.
3. **Tên gọi.** Đề xuất: `Test` = Đề, `AnswerKey` = Bảng đáp án, `Assignment` = Bài giao, `Attempt` = Lượt làm; `exam` chỉ còn là chế độ Thi. Từ điển đặt ở `CONTEXT.md` gốc repo, tách khỏi từ điển quy trình.
4. **Sửa đáp án và chấm lại.** Đề xuất: giữ một giao dịch, được hết hoặc không gì cả, dù DDD thường khuyên tách bằng event. Tách ra thì sẽ có lúc điểm cũ đi với đáp án mới.
5. **Lịch.** Đề xuất: đóng Sprint 1 (đã xong 14/14), rồi Sprint 2 = bước 1–5, Sprint 3 = bước 6–11. Không làm tính năng trên phần đang chuyển; bug P0 vẫn chen ngang. Cái giá: M5 lùi lại, và hai Sprint này không có gì mới cho người dùng.

## Phát hiện bên lề (không sửa lẫn vào refactor)

- `routes/admin.py`, duyệt giáo viên (#107): kiểm tra và cập nhật ở hai giao dịch, nên một lệnh khóa chen giữa có thể bị ghi đè thành "active". Tôi thấy khi đọc code, chưa tái hiện.
- #83 (sửa đáp án giữ hai kết nối) vẫn là issue riêng.

