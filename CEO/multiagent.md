Đặc tả Kiến trúc Hệ thống Multi-Agent (Q10)

1. Nguyên tắc thiết kế cốt lõi

Hệ thống được chia thành 5 agent dựa trên ranh giới Context và Quyền hạn (Tools) thay vì mô phỏng sơ đồ nhân sự truyền thống, nhằm:

Giữ context của phiên điều phối chính luôn sạch, tránh phình token (Context Bloat).

Triệt tiêu khoảng trống giữa yêu cầu nghiệp vụ (What) và thiết kế kỹ thuật (How).

Đảm bảo tính khách quan khi review code và viết test TDD.

2. Danh sách Agent & Phân quyền

1. Orchestrator (Trưởng nhóm)

Vai trò: Phiên chính giao tiếp trực tiếp với User. Là cầu nối duy nhất giữa User và các agent con.

Nhiệm vụ:

Tiếp nhận mục tiêu từ User, giữ trạng thái tổng thể của dự án/sprint.

Điều phối task cho các agent con, tổng hợp báo cáo ngắn gọn.

Xử lý các tình huống leo thang (ESCALATE) khi agent con bị kẹt.

Ranh giới: Không trực tiếp viết code hay dựng canvas UI để tránh làm đầy context. Chỉ lưu giữ bản tóm tắt (summary) và đường dẫn file/PR.

2. Researcher (Tra cứu - Read-only)

Vai trò: Tìm kiếm thông tin nội bộ và bên ngoài.

Nhiệm vụ:

Quét codebase hiện tại, đọc tài liệu kỹ thuật, tra cứu web.

Trả về kết luận ngắn gọn, có trích dẫn nguồn rõ ràng (file path, line number, URL).

Ranh giới: Chỉ có quyền đọc (Read-only). Giúp các agent khác không phải nạp nhiều file không liên quan vào context.

3. Architect / BA (Phân tích & Thiết kế)

Vai trò: Chuyển hóa kế hoạch thành các issue sẵn sàng để code.

Nhiệm vụ:

Đọc plan và báo cáo từ Researcher.

Đề xuất sprint và chia nhỏ thành các issue độc lập.

Viết Spec cho từng issue, bắt buộc gồm 2 phần:

Acceptance Criteria: Các điều kiện nghiệm thu và edge case bắt buộc phải có test.

Tech Spec: Thiết kế kỹ thuật ngắn gọn (file cần sửa/tạo, thay đổi schema/API, pattern áp dụng).

Ranh giới: Không trực tiếp code. Chịu trách nhiệm đảm bảo tính nhất quán kiến trúc giữa các issue.

4. Builder (Implementer & UI)

Vai trò: Thực thi từng issue độc lập. Hoạt động theo 2 chế độ:

UI Mode: Dựng nhanh canvas/prototype giao diện để Orchestrator đưa User duyệt trước khi chốt.

Core Mode: Nhận issue đã chốt, viết test bám sát Acceptance Criteria (TDD), viết code để pass toàn bộ test và mở PR.

Ranh giới: Mỗi issue phải được khởi tạo trên một phiên mới tinh (fresh context). Có thể chạy song song nhiều Builder trên các git worktree riêng biệt.

5. Reviewer (Kiểm duyệt - Fresh Context)

Vai trò: Đánh giá chất lượng PR một cách độc lập.

Nhiệm vụ:

Đọc PR với context hoàn toàn mới (không dùng chung lịch sử chat với Builder).

Review theo 3 trục: Đúng chuẩn code, Đúng Tech Spec, và Bộ test cover đủ Acceptance Criteria.

Chạy lại test, linter, build để xác minh.

Trả về 1 trong 3 trạng thái: APPROVE, REQUEST_CHANGES, hoặc ESCALATE.

Ranh giới: Không tự sửa code của Builder.

(Lưu ý: Không cần tách riêng agent Designer hoặc QA. User duyệt trực tiếp UI thông qua UI Mode của Builder và đóng vai trò QA cuối cùng bằng cách kiểm thử thực tế trên bản preview trước khi merge).

3. Luồng chạy chuẩn (Workflow)

Chốt mục tiêu: User ↔ Orchestrator thống nhất yêu cầu tính năng hoặc phạm vi sprint.

Nghiên cứu & Lập Spec:

Orchestrator gọi Researcher quét codebase và tra cứu công nghệ liên quan.

Orchestrator chuyển kết quả cho Architect / BA chia issue (kèm Acceptance Criteria và Tech Spec).

Orchestrator trình danh sách issue để User duyệt một lần trước khi triển khai.

Dựng & Duyệt UI (nếu có giao diện):

Orchestrator gọi Builder (UI Mode) dựng bản preview/canvas.

User xem qua Orchestrator, góp ý chỉnh sửa đến khi chốt giao diện.

Triển khai (TDD):

Orchestrator giao từng issue cho Builder (Core Mode) trên context sạch.

Builder viết test theo Acceptance Criteria, implement code đến khi pass test và mở PR.

Review & Vòng lặp sửa lỗi:

Orchestrator gọi Reviewer chấm PR.

Nếu REQUEST_CHANGES: Đẩy về Builder sửa và nộp lại.

Nếu APPROVE: Báo lên Orchestrator để User trải nghiệm thực tế trên preview và quyết định Merge.

4. Quy tắc kiểm soát (Guardrails)

Chống vòng lặp vô tận: Giới hạn tối đa 2 vòng REQUEST_CHANGES giữa Reviewer và Builder cho mỗi PR. Nếu quá 2 vòng vẫn chưa đạt, Reviewer bắt buộc chuyển trạng thái sang ESCALATE để Orchestrator báo lại cho User xử lý.

Chống gian lận TDD: Builder không được phép tự ý xóa hoặc làm lỏng các test case tương ứng với Acceptance Criteria do Architect/BA đề ra. Reviewer có trách nhiệm kiểm tra chéo điểm này.

Tối ưu truyền dữ liệu (Handoff): Các agent giao tiếp với nhau thông qua các artifact có cấu trúc (file Markdown spec, báo cáo research, PR diff) thay vì truyền toàn bộ lịch sử hội thoại.