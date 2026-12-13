# Quy trình phát triển

Ngôn ngữ chung để CEO và các agent nói về cách công việc đi từ ý tưởng tới `main`. Không nói về sản phẩm PANXG.

## Vai trò

**CEO**:
Người chủ dự án. Đóng vai PO: duyệt mục tiêu và danh sách issue của mỗi Sprint, tham vấn tính năng, duyệt UI trên canvas, và là người duy nhất bấm merge.
_Avoid_: user, khách hàng, PM

**Thư mục CEO**:
`CEO/` ở gốc repo: nơi duy nhất CEO ghi và sửa quyết định. Agent đọc, không bao giờ sửa; tài liệu khác trỏ tới đây thay vì chép lại.

**Agent**:
Một phiên Claude làm đúng một vai: Orchestrator, Researcher, Architect/BA, Builder hoặc Reviewer. Agent không bao giờ merge. Đặc tả đầy đủ: `CEO/multiagent.md`.
_Avoid_: bot, nhân viên

**Orchestrator**:
Phiên chính nói chuyện với CEO, cầu nối duy nhất giữa CEO và các agent khác. Giữ trạng thái Sprint, điều phối, xử lý ESCALATE; không tự viết code hay dựng canvas.
_Avoid_: trưởng nhóm, lead, main agent

**Researcher**:
Agent chỉ đọc: quét codebase, tài liệu, web; trả kết luận ngắn có nguồn (file:dòng, URL).

**Architect/BA**:
Agent biến kế hoạch thành Sprint backlog và viết Spec cho từng Issue. Không code.
_Avoid_: PM, analyst

**Builder**:
Agent làm một Issue trên phiên mới tinh. UI Mode: dựng canvas để CEO duyệt. Core Mode: TDD theo Acceptance Criteria rồi mở PR. Mỗi lúc chỉ một Builder chạy.
_Avoid_: implementer, dev, coder

**Reviewer**:
Agent đọc PR bằng phiên mới, không chung lịch sử với Builder, không tự sửa code.

## Công việc

**Sprint**:
Một GitHub Milestone có mục tiêu là một tập kịch bản nghiệm thu và hạn 1 tuần. Đạt mục tiêu thì đóng; hết hạn chưa đạt thì ghi lý do rồi mới đóng.
_Avoid_: iteration, đợt, phase

**Sprint backlog**:
Danh sách issue BA agent đề xuất cho một Sprint. Chỉ bắt đầu làm sau khi CEO duyệt cả danh sách.
_Avoid_: todo list, kế hoạch tuần

**Issue**:
Một lát dọc: một thay đổi xuyên DB, API, UI và test, demo được riêng, vừa một phiên agent. Một issue sinh đúng một PR và ghi rõ issue nào chặn nó.
_Avoid_: task, ticket, story

**Việc phát sinh**:
Việc agent phát hiện giữa Sprint mà không nằm trong issue đang làm. Thành issue mang nhãn `needs-triage`, không tự vào Sprint; riêng P0 trên `main` thì báo CEO ngay.
_Avoid_: scope creep, việc thêm

**Cần design**:
Trạng thái của issue có UI mới chưa được CEO duyệt trên canvas (nhãn `needs-design`). Issue ở trạng thái này không được bắt đầu code.

**Retro**:
Ghi chép ngắn khi đóng Sprint: cái gì trôi, cái gì vướng, quy trình sửa gì.
_Avoid_: báo cáo sprint, post-mortem

**Preview**:
Bản chạy nhánh của một PR đã APPROVE trên máy CEO (localhost), kèm tài khoản mẫu và vài bước thử. CEO thử preview rồi mới merge.
_Avoid_: staging, môi trường test

**Merge**:
Squash merge do CEO bấm: mỗi Issue thành đúng một commit trên `main`, tiêu đề PR là tiêu đề commit.

## Review

**Mức độ lỗi**:
Thang P0–P3 Reviewer dùng cho mỗi phát hiện. P0: lộ dữ liệu, mất bài, sai điểm, CI đỏ, migration hỏng dữ liệu, đưa secret hoặc đáp án đề thật hoặc dữ liệu học viên thật lên repo (repo public). P1: sai so với issue hoặc kịch bản nghiệm thu, hành vi mới không có test, vi phạm quy tắc dự án. P2: khó bảo trì. P3: góp ý nhỏ.
_Avoid_: severity, critical/major/minor

**Spec**:
Phần Architect/BA viết cho mỗi Issue, gồm Acceptance Criteria (điều kiện nghiệm thu và edge case bắt buộc có test) và Tech Spec (file cần sửa, thay đổi schema/API, pattern áp dụng).
_Avoid_: requirement, ticket description

**Kết luận review**:
Một trong ba: APPROVE (không còn P0/P1, chờ CEO thử và merge), REQUEST_CHANGES (Builder sửa), ESCALATE (quá 2 vòng hoặc kẹt, Orchestrator hỏi CEO). Review theo 3 trục: đúng chuẩn code, đúng Tech Spec, test phủ đủ Acceptance Criteria. Đăng thành bình luận trên PR.
_Avoid_: GitHub approve (tài khoản không tự approve PR của mình được), "sẵn sàng merge"
