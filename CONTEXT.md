# PANXG English

Từ điển sản phẩm: mỗi khái niệm một tên, dùng chung cho tài liệu, giao diện và code. Tên trong ngoặc là tên dùng trong code. Từ điển quy trình nằm ở `docs/process/CONTEXT.md`.

## Đề (authoring)

**Đề** (`Test`):
Một bài Reading của một giáo viên, gồm các phần và câu hỏi. Vòng đời: nháp, đã publish, lưu trữ; chỉ đề đã publish mới giao được.
_Avoid_: exam, bài thi, paper

**Đề IELTS chuẩn**:
Loại đề đúng cấu trúc IELTS Academic, 40 câu. Loại duy nhất có band ước tính.

**Đề theo khóa**:
Loại đề có cấu trúc tự do theo khóa học. Chỉ có số câu đúng và tỷ lệ, không bao giờ có band.
_Avoid_: course test, đề mini

**Phần** (`Section`):
Một đoạn bài đọc của Đề cùng các câu hỏi của nó.
_Avoid_: part

**Câu hỏi** (`Question`):
Một câu được đánh số trong Đề, thuộc đúng một Dạng câu.
_Avoid_: item

**Dạng câu**:
Kiểu hỏi theo IELTS, ví dụ nối tiêu đề, điền từ, True/False/Not Given. Các dạng gần nhau gộp thành Nhóm dạng câu.

**Bảng đáp án** (`AnswerKey`):
Đáp án được chấp nhận cho mọi câu của một Đề. Có thể có nhiều phiên bản.
_Avoid_: key, đáp án mẫu

**Duyệt câu**:
Giáo viên xác nhận đáp án của từng câu là đúng. Đáp án câu đó đổi thì phải duyệt lại; chưa duyệt đủ mọi câu thì không publish được Đề.
_Avoid_: duyệt đáp án (không rõ là duyệt câu hay phiên bản)

**Phiên bản đã duyệt**:
Phiên bản Bảng đáp án được khóa khi publish Đề hoặc khi Sửa đáp án. Dùng để Chấm và không đổi nữa.

**Sửa đáp án**:
Giáo viên thay đáp án của Đề đã publish. Sinh ra một Phiên bản đã duyệt mới và kéo theo Chấm lại.

## Giao và làm bài (delivery)

**Bài giao** (`Assignment`):
Một Đề giao cho học viên của một Lớp, có giờ mở, Hạn nộp, số lượt làm, chế độ và cách Công bố.
_Avoid_: bài tập, homework

**Thi** (`exam`):
Chế độ làm bài giữ kín kết quả tới khi Công bố. Chỉ Lượt làm đầu tiên của học viên tính vào tiến độ. `exam` chỉ có nghĩa này, không dùng để gọi Đề, Bài giao hay Lượt làm.

**Luyện tập** (`practice`):
Chế độ làm bài xem được kết quả ngay khi bài đã chốt; không tính chung với Thi.

**Hạn nộp**:
Mốc cuối của Bài giao. Từ mốc này không ai bắt đầu lượt mới được.
_Avoid_: deadline (dễ lẫn với Hết giờ)

**Lượt làm** (`Attempt`):
Một lần một học viên làm một Bài giao, từ lúc vào phòng thi tới khi chốt.
_Avoid_: submission, bài nộp, bài làm

**Hết giờ**:
Mốc cuối của riêng một Lượt làm, tính theo đồng hồ của hệ thống.

**Thời gian ân hạn** (`grace`):
30 giây sau Hết giờ mà câu trả lời gửi tới vẫn được tính. Đến sau nữa là Câu trả lời muộn: được lưu nhưng không tính điểm.
_Avoid_: gia hạn

**Chốt bài** (`settle`):
Kết thúc một Lượt làm và chấm điểm ngay, do học viên nộp hoặc do hệ thống tự nộp sau Thời gian ân hạn. Bài đã chốt không mở lại.
_Avoid_: finalize, đóng bài

**Công bố**:
Thời điểm học viên được xem kết quả của một Lượt làm: điểm, band, đáp án, đúng sai, Lời giải thích, Nhận xét và Nguyên nhân lỗi. Trước đó không thấy phần nào. Giáo viên chọn cách công bố theo từng Bài giao; Luyện tập thì công bố ngay khi chốt.
_Avoid_: publish (dành cho Đề), trả bài

## Chấm (grading)

**Chấm**:
So câu trả lời với Phiên bản đã duyệt mới nhất theo luật cố định. Cùng đầu vào luôn ra cùng kết quả; AI không tham gia.

**Kết quả chấm**:
Số câu đúng, tỷ lệ và từng câu đúng hay sai của một lần Chấm, gắn với phiên bản đáp án đã dùng. Không bị sửa: chấm lại thì thêm kết quả mới.

**Chấm lại**:
Chấm mọi Lượt làm đã chốt của Đề theo đáp án vừa sửa. Nhận xét và Nguyên nhân lỗi đã ghi vẫn giữ.
_Avoid_: regrade, tính lại điểm

**Band ước tính**:
Mức IELTS quy đổi từ số câu đúng của Đề IELTS chuẩn. Luôn ghi rõ là ước tính.
_Avoid_: điểm IELTS

## Chữa bài (review)

**Nhận xét** (`Comment`):
Lời giáo viên viết cho một câu trong một Lượt làm đã chốt. Học viên thấy sau khi Công bố.
_Avoid_: feedback, ghi chú, lời giải thích

**Nguyên nhân lỗi** (`Cause`):
Lý do chính giáo viên gắn cho một câu sai: từ vựng, paraphrase, bẫy đề, ngữ pháp, thiếu thời gian hoặc chính tả. Mỗi câu tối đa một nguyên nhân; câu đúng không có.
_Avoid_: lý do sai, tag

**Thống kê Bài giao**:
Tổng hợp kết quả của những học viên đã làm một Bài giao theo câu, dạng câu và nguyên nhân lỗi.

## Trợ giảng AI (tutoring)

**Lời giải thích** (`Explanation`):
Đoạn AI viết cho biết vì sao đáp án của một câu là đúng và các lựa chọn khác sai. Thuộc về câu hỏi, dùng chung cho mọi học viên, không ảnh hưởng điểm.
_Avoid_: nhận xét, feedback

**Hỏi đáp**:
Cuộc trò chuyện giữa học viên và AI. Bị chặn khi học viên có Lượt làm còn giờ, tính cả Thời gian ân hạn.
_Avoid_: chatbot

## Lớp học (classroom)

**Lớp** (`Classroom`):
Nhóm học viên của một giáo viên. Lớp đã lưu trữ không nhận Bài giao mới.
_Avoid_: khóa, course

**Mã mời**:
Mã giáo viên phát để học viên vào Lớp; có hạn và tắt được, và không dùng được khi giáo viên đang bị khóa.

## Người dùng (identity)

**Giáo viên**:
Người sở hữu Đề, Lớp và Bài giao. Không thấy dữ liệu của giáo viên khác.

**Học viên**:
Người học thuộc một giáo viên, có thể ở nhiều Lớp của giáo viên đó.

**Admin**:
Người vận hành, duyệt và khóa tài khoản giáo viên. Không đọc được đáp án.

**Đồng ý**:
Xác nhận của người dùng cho từng mục đích xử lý dữ liệu, ví dụ dùng AI, kèm phiên bản điều khoản.
