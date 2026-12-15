# Product Spec tổng thể: Nền tảng luyện IELTS cho giáo viên và học viên

| Mục | Giá trị |
|---|---|
| Phiên bản | 1.1 |
| Cập nhật | 2026-11-21 |
| Trạng thái | APPROVED (PO duyệt ngày 2026-11-21). Các câu hỏi còn mở ở mục 13 vẫn chờ quyết định |
| Phạm vi | Toàn bộ sản phẩm ở trạng thái đích. Plan MVP là tài liệu riêng, viết sau khi spec này được duyệt |
| Đầu vào | [Idea](../CEO/idea.md), [Báo cáo research](<reports/Khám phá sản phẩm luyện IELTS.md>) |
| Người đọc | Product Owner (PO), Coding Agent |

**Nhãn:** DECISION (PO đã chốt), RECOMMENDATION (BA đề xuất, chờ PO), ASSUMPTION (chưa kiểm chứng), HYPOTHESIS (cần kiểm tra), VERIFIED (có nguồn, xem báo cáo research).

Spec này mô tả sản phẩm cần làm gì và vì sao. Kiến trúc, công nghệ và cấu trúc code thuộc quyền Coding Agent.

---

## 1. Tổng quan sản phẩm

### 1.1 Vấn đề

Giáo viên IELTS độc lập khó nắm tiến độ từng học viên, đồng thời mất nhiều công ra đề, tổ chức kiểm tra và tổng hợp điểm (DECISION: đây là hai vấn đề ưu tiên). Học viên cần luyện đều và cần hiểu vì sao mình sai, thay vì chỉ nhận một con số.

### 1.2 Tầm nhìn

Một không gian duy nhất nơi giáo viên biến tài liệu của mình thành bài kiểm tra chấm được, biết chính xác cần dạy gì tiếp theo, còn học viên luyện đủ 4 kỹ năng hằng ngày với một trợ giảng AI hiểu bài làm của họ.

### 1.3 Định vị (RECOMMENDATION)

"Cách nhanh nhất để giáo viên IELTS độc lập tổ chức, chấm và phân tích đề của chính mình." Sản phẩm không cạnh tranh bằng kho đề lớn hay bằng lời hứa AI chấm thay giáo viên.

### 1.4 Người dùng

| Vai trò | Mô tả | Nhu cầu chính |
|---|---|---|
| Giáo viên | Giáo viên IELTS độc lập. Hiện có một người là PO | Tạo đề nhanh, giao bài, xem insight, can thiệp đúng chỗ |
| Học viên | Người học trong lớp của giáo viên, có thể dưới 18 tuổi (ASSUMPTION) | Luyện tập, làm bài, xem kết quả, hỏi AI, giữ nhịp học |
| Admin | Người vận hành nền tảng, hiện là PO | Cấp tài khoản giáo viên, xử lý khiếu nại, giám sát chi phí AI |
| Phụ huynh (tương lai) | Người giám hộ của học viên dưới 18 tuổi | Đồng ý xử lý dữ liệu, có thể nhận báo cáo |

### 1.5 Mục tiêu và chỉ số

| ID | Mục tiêu | Chỉ số | Ngưỡng |
|---|---|---|---|
| G1 | Giảm công tạo và tổ chức đề | Số phút từ tài liệu đến bài đã giao | Chốt sau khi đo baseline |
| G2 | Điểm số đáng tin | Số lần sửa điểm do đáp án sai trên mỗi đề | Chốt sau baseline |
| G3 | Giáo viên hành động từ dữ liệu | Số lần giao bài ôn sau khi xem báo cáo | Chốt sau baseline |
| G4 | Học viên luyện đều | Tỷ lệ hoàn thành bài giao, số ngày học mỗi tuần | Chốt sau baseline |
| G5 | AI hữu ích và đúng | Tỷ lệ phản hồi bị đánh dấu sai, chi phí AI mỗi học viên | Theo mục 8.6 |

---

## 2. Quyết định và giả định hiện hành

| ID | Nội dung | Trạng thái |
|---|---|---|
| D-01 | Sản phẩm hỗ trợ nhiều giáo viên, dữ liệu tách theo giáo viên. Giai đoạn đầu chỉ có một giáo viên thật | DECISION |
| D-02 | Giáo viên tạo đề bằng hai cách: upload PDF hoặc template | DECISION |
| D-03 | Cả hai cách đều có đáp án nhập tay hoặc quét ảnh để chấm tự động | DECISION |
| D-04 | Nguồn đề khoảng 50% sách thương mại, 50% tự biên soạn | DECISION (ước lượng của PO) |
| D-05 | Đề thương mại được upload trọn PDF cho lớp riêng. PO đã được thông báo và chấp nhận rủi ro bản quyền (R-01) | DECISION |
| D-06 | Sản phẩm đích gồm Reading, Writing, Listening, Speaking. Triển khai dần, bắt đầu từ Reading | DECISION về hướng; thứ tự chi tiết chốt ở plan MVP |
| D-07 | Tách rõ Backend và AI | DECISION |
| D-08 | Hệ thống AI có 1 trợ lý chung và 4 trợ lý kỹ năng, mỗi trợ lý có skill riêng, thiết kế harness tham khảo tài liệu chính thức của Claude Code | DECISION về trải nghiệm; xem mục 8.2 về cách hiện thực |
| D-09 | Pilot hiện có 1 giáo viên và 1 học viên 19 tuổi, kiểm tra 1 tháng/lần | DECISION (dữ kiện từ PO) |
| D-10 | Sau bài thi, giáo viên xem điểm, chữa từng lỗi sai và xem thống kê theo dạng bài cùng các insight khác | DECISION |
| D-11 | Khi không có giáo viên, AI chữa bài thay giáo viên và học viên được hỏi đáp trực tiếp với AI về bài thi của mình | DECISION |
| D-12 | Đề PDF giữ nguyên, hiển thị cạnh khung đáp án. Không tách thành đề tương tác | DECISION |
| D-13 | Pilot dùng IELTS Academic. General Training để sau | DECISION |
| D-14 | Giáo viên chọn thời điểm AI chữa bài theo từng bài giao; mặc định AI chữa ngay sau khi nộp | DECISION |
| D-15 | Theo các mặc định PO không thay đổi: MVP chỉ có Reading; chấp nhận T/F thay TRUE/FALSE và cả chính tả Anh/Mỹ; không phân biệt hoa thường; câu nhiều đáp án tính mỗi đáp án đúng 1 điểm, không phân biệt thứ tự; làm lại thì tiến độ tính lần đầu; máy tính là thiết bị chuẩn cho bài full | DECISION |
| D-16 | Có hai loại đề. "IELTS chuẩn" có band ước tính. "Kiểm tra theo khóa" có cấu trúc tự do, chỉ hiện điểm, tỷ lệ đúng và tiến độ theo Unit hoặc chủ đề, không quy đổi band | DECISION |
| D-17 | Bảng quy đổi band ở mục 4 của MVP_PLAN được duyệt, chỉ áp dụng cho đề IELTS chuẩn Academic | DECISION |
| D-18 | Tạo đề bằng template (CNT-02) làm ngay sau pilot đầu tiên, không nằm trong bản MVP đầu | DECISION |
| D-19 | Đáp án PDF do PO cung cấp là nguồn chuẩn của đề pilot, xem `PILOT_EXAM_KEY.md` (chỉ có trên máy PO, không công khai) | DECISION |
| D-20 | Đề pilot chấp nhận `NG` cho Not Given, số ở câu 23 (`3`, `platform 3`) và mạo từ đứng đầu nếu vẫn trong giới hạn từ | DECISION |
| A-04 | Pilot chỉ nhận người từ 18 tuổi; luồng người giám hộ (ACC-05) làm khi mở cho học viên dưới 18 | DECISION (theo D-15) |
| A-01 | Mỗi học viên thuộc một giáo viên, có thể học nhiều lớp của giáo viên đó | ASSUMPTION |
| A-02 | Đề của giáo viên nào chỉ giáo viên đó dùng | ASSUMPTION |
| A-03 | Tài khoản giáo viên do Admin cấp ở giai đoạn đầu | RECOMMENDATION |

---

## 3. Vai trò và phân quyền

| Năng lực | Học viên | Giáo viên | Admin |
|---|---|---|---|
| Làm bài được giao, luyện tập | Có | Xem trước | Không |
| Xem kết quả | Của mình | Học viên của mình | Chỉ khi xử lý sự cố, có ghi log |
| Tạo, sửa, publish đề | Không | Đề của mình | Không |
| Quản lý lớp, mời học viên | Không | Lớp của mình | Không |
| Sửa đáp án, chấm lại | Không | Đề của mình | Không |
| Duyệt, sửa điểm Writing và Speaking | Không | Học viên của mình | Không |
| Xem dashboard | Của mình | Lớp của mình | Chỉ số vận hành tổng hợp |
| Chat với AI | Có, trong hạn mức | Có, trong hạn mức | Không |
| Cấp hoặc khóa tài khoản giáo viên | Không | Không | Có |
| Gỡ nội dung theo khiếu nại | Không | Đề của mình | Có |

**Quy tắc bắt buộc:** phân quyền do Backend thực thi trên mọi yêu cầu, kể cả yêu cầu từ AI. Giáo viên không thể đọc dữ liệu của giáo viên khác.

---

## 4. Bản đồ chức năng

| Mã | Module | Mục đích | Bên chịu trách nhiệm chính |
|---|---|---|---|
| ACC | Tài khoản, đồng ý | Đăng nhập, hồ sơ, tuổi, đồng ý dữ liệu | Backend |
| CLS | Lớp học | Lớp, mời học viên, thành viên | Backend |
| CNT | Ngân hàng đề | Tạo, quản lý, publish đề | Backend, AI hỗ trợ |
| KEY | Bảng đáp án | Nhập, quét, duyệt đáp án | Backend, AI hỗ trợ quét |
| ASG | Giao bài | Giao đề, hạn nộp, nhắc | Backend |
| EXM | Phòng thi | Làm bài có giờ, autosave, nộp bài | Backend |
| GRD | Chấm điểm | Chấm quy tắc, band, chấm lại | Backend |
| RDG | Reading | Bộ đề, bài đọc 5 phút, review lỗi | Backend, AI giải thích |
| LST | Listening | Bộ đề, nghe chép chính tả theo masking | Backend, AI giải thích |
| WRT | Writing | Bộ đề, luyện viết có AI, review | Backend, AI phản hồi |
| SPK | Speaking | Luyện nói, thi thử, phản hồi | Backend, AI phản hồi |
| PRG | Tiến độ, insight | Dashboard học viên và giáo viên | Backend |
| HAB | Thói quen học | Streak, nhắc nhở, động viên | Backend, AI viết lời nhắn |
| DOC | Tài liệu cá nhân | Lưu tài liệu, hỏi đáp trên tài liệu | Backend, AI |
| AIA | Hệ thống trợ lý AI | Trợ lý chung và 4 trợ lý kỹ năng | AI, Backend kiểm soát |
| ADM | Quản trị | Tài khoản, khiếu nại, hạn mức, chi phí | Backend |

---

## 5. Dữ liệu nghiệp vụ

| Thực thể | Thông tin chính | Quan hệ |
|---|---|---|
| User | Vai trò, hồ sơ, nhóm tuổi, trạng thái | Là giáo viên, học viên hoặc admin |
| Consent | Mục đích, phiên bản điều khoản, thời điểm, người đồng ý | Thuộc User |
| Class | Tên, mục tiêu band, mã mời, trạng thái | Thuộc một giáo viên, có nhiều học viên |
| Test | Kỹ năng, loại đề (IELTS chuẩn/Theo khóa), Academic/GT nếu là IELTS chuẩn, Unit hoặc chủ đề, nguồn, loại tạo, trạng thái, phiên bản | Thuộc một giáo viên |
| TestAsset | PDF, audio, ảnh | Thuộc Test |
| Section | Thứ tự, nội dung hoặc khoảng trang | Thuộc Test |
| Question | Số câu, dạng câu, nội dung nếu có | Thuộc Section |
| AnswerKey | Đáp án, biến thể, giới hạn từ, cách tính điểm, người duyệt | Thuộc Question, có lịch sử sửa |
| Assignment | Lớp hoặc học viên, thời gian mở, hạn nộp, số lần làm, chế độ | Liên kết Test và Class |
| Attempt | Trạng thái, giờ bắt đầu và nộp, thiết bị, điều kiện làm bài | Thuộc học viên và Assignment |
| Response | Câu trả lời, đúng/sai, thời gian nếu có | Thuộc Attempt |
| Score | Điểm thô, band ước tính, nguồn điểm, người duyệt | Thuộc Attempt |
| Feedback | Nội dung, tác giả (AI/giáo viên), trạng thái duyệt | Thuộc Attempt hoặc Response |
| PracticeSession | Loại luyện tập, kết quả | Thuộc học viên |
| StreakDay | Ngày, hoạt động đủ điều kiện | Thuộc học viên |
| Conversation | Trợ lý, ngữ cảnh, tin nhắn | Thuộc User |
| LearnerMemory | Mục tiêu, lỗi lặp lại, ghi chú học tập | Thuộc học viên, học viên xem và xóa được |
| Document | Tệp, trạng thái xử lý | Thuộc User |
| ContentReport | Người báo, nội dung, hạn xử lý, kết quả | Liên kết Test |
| AuditLog | Người thực hiện, hành động, trước/sau | Toàn hệ thống |

**Dạng câu hỏi Reading chuẩn:** Multiple choice; Identifying information (True/False/Not Given); Identifying writer's views (Yes/No/Not Given); Matching information; Matching headings; Matching features; Matching sentence endings; Sentence completion; Summary/note/table/flow-chart completion; Diagram label completion; Short-answer questions.

---

## 6. Yêu cầu chức năng

Độ ưu tiên ở đây là giá trị trong sản phẩm đích: **Core** (thiếu thì sản phẩm không đạt mục đích), **High**, **Medium**. Việc đưa vào MVP sẽ quyết định ở plan MVP.

### 6.1 ACC: Tài khoản và đồng ý

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| ACC-01 | Đăng nhập, đăng xuất, khôi phục mật khẩu | Core | Người dùng bị khóa không đăng nhập được |
| ACC-02 | Admin cấp tài khoản giáo viên | Core | Tài khoản mới chỉ thấy không gian dữ liệu của mình |
| ACC-03 | Học viên đăng ký qua link hoặc mã mời | Core | Sau đăng ký, học viên nằm đúng lớp; mã hết hạn bị từ chối |
| ACC-04 | Thu nhóm tuổi và đồng ý theo từng mục đích | Core | Không xử lý theo mục đích chưa được đồng ý; lưu được bằng chứng |
| ACC-05 | Luồng đồng ý của người giám hộ cho học viên dưới 18 tuổi | Core | Chưa đủ đồng ý thì không dùng được tính năng liên quan |
| ACC-06 | Xem, sửa, xuất, xóa dữ liệu và rút đồng ý | High | Yêu cầu được theo dõi và xử lý trong thời hạn ở mục 9.2 |

### 6.2 CLS: Lớp học

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| CLS-01 | Tạo, sửa, lưu trữ lớp | Core | Lớp lưu trữ không nhận bài giao mới, dữ liệu cũ vẫn xem được |
| CLS-02 | Mời học viên bằng link hoặc mã | Core | Giáo viên có thể đổi hoặc tắt mã |
| CLS-03 | Thêm, xóa học viên khỏi lớp | Core | Học viên bị xóa mất quyền xem đề của lớp; kết quả cũ vẫn được giữ |
| CLS-04 | Mục tiêu band và ngày thi của học viên | High | Hiển thị trong hồ sơ và dashboard |

### 6.3 CNT: Ngân hàng đề

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| CNT-01 | Tạo đề bằng upload PDF | Core | PDF hợp lệ xem được; tệp lỗi có thông báo rõ |
| CNT-02 | Tạo đề theo template cho từng kỹ năng | Core | Đề tuân thủ schema, thiếu trường bắt buộc thì không publish được |
| CNT-03 | Khai báo cấu trúc: kỹ năng, loại đề, số passage, thời gian tổng và gợi ý theo passage, số câu | Core | Số câu trong cấu trúc khớp với bảng đáp án; đề theo khóa được phép khác cấu trúc IELTS (ví dụ 5 passage, 120 phút) |
| CNT-04 | Khai báo nguồn đề: tự soạn, được cấp phép, thương mại, khác | Core | Mọi đề có nguồn; dùng cho quản lý rủi ro |
| CNT-05 | Vòng đời Nháp → Đã publish → Lưu trữ | Core | Chỉ đề đã publish mới giao được |
| CNT-06 | Xem trước dưới góc nhìn học viên | High | Xem trước không tạo Attempt |
| CNT-07 | Nhân bản, phiên bản hóa đề | High | Sửa đề đã có bài làm tạo phiên bản mới, kết quả cũ gắn phiên bản cũ |
| CNT-08 | Gắn thẻ band, chủ đề, độ khó | Medium | Lọc được trong ngân hàng đề |
| CNT-09 | Hỗ trợ đề mini và đề full 4 kỹ năng | High | Đề full gom được 4 đề kỹ năng thành một lượt thi |
| CNT-10 | Khai báo riêng trang bài đọc và trang câu hỏi của từng passage trong PDF | Core | Phòng thi, màn hình review và AI mở đúng cả hai phần của câu đang xét |
| CNT-11 | Chọn loại đề khi tạo đề | Core | Đề theo khóa không bao giờ sinh ra band |
| CNT-12 | Gắn Unit hoặc chủ đề cho đề, passage hoặc nhóm câu | High | Dùng được cho PRG-13 |
| CNT-13 | Nhận dạng chữ cho PDF dạng ảnh để AI sử dụng | Core | PDF không có lớp chữ vẫn dùng được; nhận dạng lỗi không chặn việc thi và chấm |

### 6.4 KEY: Bảng đáp án

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| KEY-01 | Nhập đáp án theo số câu | Core | Nhập nhanh được bằng bàn phím hoặc dán danh sách |
| KEY-02 | Gán dạng câu theo dải | Core | Gán được "câu 1–6 = T/F/NG" trong một thao tác |
| KEY-03 | Khai báo biến thể và giới hạn từ | Core | Áp dụng đúng khi chấm |
| KEY-04 | Quét ảnh hoặc PDF đáp án để điền bản nháp | Core | Mỗi đáp án hiện cạnh vùng ảnh gốc; câu không chắc được đánh dấu |
| KEY-05 | Giáo viên duyệt toàn bộ đáp án | Core | Không publish khi còn câu chưa duyệt, thiếu đáp án hoặc thiếu dạng câu |
| KEY-06 | Sửa đáp án sau khi đã có bài nộp | Core | Tự chấm lại bài bị ảnh hưởng, lưu lịch sử, báo cho giáo viên số bài đổi điểm |

### 6.5 ASG: Giao bài

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| ASG-01 | Giao đề cho lớp hoặc từng học viên | Core | Chỉ người được giao thấy và truy cập được đề |
| ASG-02 | Đặt giờ mở, hạn nộp, thời lượng, số lần làm | Core | Ngoài khung giờ không bắt đầu được |
| ASG-03 | Chế độ Thi (tính giờ, không xem đáp án) và Luyện tập | Core | Chế độ được lưu trong Attempt; dashboard tách hai loại |
| ASG-04 | Chọn thời điểm công bố kết quả và đáp án | High | Trước thời điểm đó học viên không truy cập được đáp án |
| ASG-05 | Theo dõi ai đã làm, đang làm, chưa làm | Core | Trạng thái chính xác theo Attempt |
| ASG-06 | Nhắc học viên chưa nộp | High | Không gửi cho học viên đã nộp |

### 6.6 EXM: Phòng thi

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| EXM-01 | Giao diện đề và khung trả lời song song | Core | Chuyển câu nhanh, thấy câu đã/chưa trả lời |
| EXM-02 | Đồng hồ do server kiểm soát | Core | Đổi giờ máy hoặc tải lại trang không kéo dài thời gian |
| EXM-03 | Tự động lưu | Core | Mất mạng rồi vào lại, câu đã lưu vẫn còn |
| EXM-04 | Tự nộp khi hết giờ | Core | Bài được nộp với các câu đã lưu |
| EXM-05 | Đánh dấu câu để xem lại | High | Đánh dấu không ảnh hưởng điểm |
| EXM-06 | Highlight và ghi chú trên đề | High | Với PDF, phạm vi chốt ở OQ-02 |
| EXM-07 | Ghi nhận loại thiết bị | High | Dashboard phân biệt được kết quả theo thiết bị |
| EXM-08 | Bảo vệ đáp án | Core | Đáp án và kết quả đúng/sai không được gửi xuống client trước thời điểm công bố |
| EXM-09 | Xem được bài đọc và câu hỏi khi chúng nằm ở các trang PDF khác nhau | Core | Chuyển giữa hai phần bằng một thao tác, không mất vị trí đang đọc và câu trả lời đang nhập |

### 6.7 GRD: Chấm điểm

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| GRD-01 | Chấm tự động Reading và Listening | Core | Cùng đầu vào luôn cho cùng kết quả |
| GRD-02 | Quy đổi điểm thô sang band ước tính cho đề IELTS chuẩn | Core | Luôn hiển thị nhãn "ước tính" và phiên bản bảng quy đổi; đề theo khóa chỉ hiện điểm và tỷ lệ đúng |
| GRD-03 | Giáo viên chấm tay từng câu khi cần | High | Ghi lý do và lịch sử, không bị chấm lại đè mất |
| GRD-04 | Điểm Writing và Speaking có nguồn rõ ràng | Core | Phân biệt "AI ước tính" và "giáo viên xác nhận" |
| GRD-05 | Tính overall band | High | Đúng quy tắc BR-07 |

### 6.8 RDG: Reading

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| RDG-01 | Làm bộ đề có giới hạn thời gian | Core | Dùng EXM và GRD |
| RDG-02 | Bài đọc 5 phút với 1–3 câu hỏi để luyện hằng ngày | High | Hoàn thành được tính vào streak |
| RDG-03 | Review sau bài: đáp án, câu sai, dạng câu | Core | Hiện đúng theo thời điểm công bố |
| RDG-04 | Hỏi AI về lỗi sai | High | AI bám vào đoạn văn, đáp án đã duyệt và câu trả lời của học viên |
| RDG-05 | Đề xuất bài ôn theo dạng câu yếu | Medium | Đề xuất ghi rõ căn cứ và số câu |
| RDG-06 | Giáo viên chữa từng câu sai bằng nhận xét | Core | Học viên thấy nhận xét ngay tại câu tương ứng |
| RDG-07 | Gắn nguyên nhân lỗi cho câu sai: từ vựng, paraphrase, bẫy đề, ngữ pháp, thiếu thời gian, chính tả | High | Giáo viên sửa được nhãn; thống kê được theo nguyên nhân |
| RDG-08 | AI chữa bài sau thi khi không có giáo viên | Core | Mỗi câu sai có giải thích dựa trên đáp án đã duyệt và trích dẫn từ đề; có nhãn do AI tạo |

### 6.9 LST: Listening

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| LST-01 | Làm bộ đề Listening có giờ | Core | Quy tắc phát audio theo chế độ, chốt ở OQ-08 |
| LST-02 | Nghe chép chính tả | High | So sánh từng từ, hiện lỗi sai |
| LST-03 | Độ khó tăng theo masking | High | Tỷ lệ từ bị che tăng theo cấp; cấp độ được lưu |
| LST-04 | Điều chỉnh tốc độ, nghe lại ở chế độ luyện tập | Medium | Không có trong chế độ Thi |
| LST-05 | Review có transcript và hỏi AI | High | Transcript đã được giáo viên duyệt hoặc có nguồn rõ |

### 6.10 WRT: Writing

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| WRT-01 | Làm bộ đề Task 1, Task 2 có giờ | Core | Có đếm từ, autosave, tự nộp |
| WRT-02 | AI review sau khi nộp theo 4 tiêu chí IELTS | Core | Có nhận xét theo tiêu chí, khoảng band ước tính, trích câu trong bài |
| WRT-03 | Hỏi đáp với AI về bài viết | High | Ngữ cảnh gồm đề, bài viết, feedback |
| WRT-04 | Mode luyện tập có AI panel realtime | High | Panel cập nhật trong lúc viết, không chặn thao tác gõ; nội dung xem OQ-05 |
| WRT-05 | Giáo viên duyệt, sửa điểm và nhận xét | Core | Điểm giáo viên được ưu tiên khi tính tiến độ |
| WRT-06 | So sánh các bản viết | Medium | Thấy thay đổi và tiến bộ theo tiêu chí |

### 6.11 SPK: Speaking (đề xuất, PO chưa định hình)

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| SPK-01 | Thi thử Part 1, 2, 3 bằng ghi âm theo thời gian chuẩn | High | Part 2 có 1 phút chuẩn bị; bài ghi âm được lưu |
| SPK-02 | Transcript và phản hồi AI theo 4 tiêu chí | High | Có nhãn ước tính, chỉ ra đoạn cụ thể |
| SPK-03 | Giáo viên nghe, chấm, nhận xét | High | Điểm giáo viên được ưu tiên |
| SPK-04 | Luyện nói theo câu hỏi ngắn hằng ngày | Medium | Tính vào streak |
| SPK-05 | Hội thoại trực tiếp với giám khảo AI | Medium | Cần đánh giá riêng về độ trễ, chi phí, dữ liệu giọng nói |

### 6.12 PRG: Tiến độ và insight

**Giáo viên:**

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| PRG-01 | Radar 4 kỹ năng theo học viên | Core | Kỹ năng chưa đủ dữ liệu hiển thị "chưa đủ dữ liệu", không vẽ thành 0 |
| PRG-02 | Radar hoặc bảng theo dạng câu và nhóm dạng câu (BR-18) | Core | Mỗi điểm hiện số đúng trên tổng số câu, ví dụ 2/4 |
| PRG-03 | Xu hướng band theo thời gian | Core | Tách chế độ Thi và Luyện tập; có nhãn ước tính |
| PRG-04 | Tổng quan lớp: điểm, tỷ lệ nộp, dạng câu yếu | Core | Lọc được theo thời gian, đề |
| PRG-05 | Phân tích câu trong một đề: câu sai nhiều, đáp án sai phổ biến | Core | Từ câu xem được danh sách học viên liên quan |
| PRG-06 | Danh sách học viên cần chú ý: chưa nộp, không hoạt động, giảm liên tục | High | Hiển thị lý do, dùng BR-10 |
| PRG-07 | Heatmap học viên × dạng câu | High | Ô ít dữ liệu được làm mờ |
| PRG-08 | Từ insight giao bài ôn | High | Tạo được Assignment từ nhóm học viên và dạng câu |
| PRG-09 | Xuất báo cáo học viên | Medium | Chỉ gồm học viên của giáo viên đó |

**Học viên:**

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| PRG-10 | Dashboard cá nhân: band, 4 kỹ năng, lịch sử | Core | Chỉ thấy dữ liệu của mình |
| PRG-11 | Tiến tới mục tiêu band | High | Không hứa kết quả thi thật |
| PRG-12 | Điểm mạnh, điểm yếu theo dạng câu | High | Tuân thủ BR-09 |
| PRG-13 | Tiến độ theo Unit hoặc chủ đề cho đề theo khóa | High | Thấy tỷ lệ đúng theo Unit hoặc chủ đề qua các bài |
| PRG-14 | Tách xu hướng theo loại đề | Core | Không vẽ đề IELTS chuẩn và đề theo khóa trên cùng một đường điểm |

### 6.13 HAB: Thói quen học

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| HAB-01 | Streak học tập | High | Tính theo BR-11, do Backend quyết định |
| HAB-02 | Mục tiêu học hằng ngày | Medium | Học viên chỉnh được |
| HAB-03 | Nhắc nhở hằng ngày | High | Tắt được, tôn trọng khung giờ, không nhắc khi đã học xong |
| HAB-04 | Lời động viên cá nhân hóa | Medium | AI chỉ dùng dữ liệu tiến độ thật do Backend cung cấp |
| HAB-05 | Bảo vệ streak (ngày nghỉ) | Medium | Giảm tác động tiêu cực khi mất streak |

### 6.14 DOC: Tài liệu cá nhân

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| DOC-01 | Học viên lưu, sắp xếp tài liệu | High | Chỉ chủ sở hữu truy cập được |
| DOC-02 | Hỏi đáp với trợ lý trên tài liệu | High | Câu trả lời dẫn được vị trí trong tài liệu; không tìm thấy thì nói rõ |
| DOC-03 | Lưu từ vựng, ghi chú từ tài liệu và feedback | Medium | Xem lại được theo chủ đề |

### 6.15 ADM: Quản trị

| ID | Yêu cầu | Ưu tiên | Tiêu chí chấp nhận |
|---|---|---|---|
| ADM-01 | Quản lý tài khoản giáo viên | Core | Khóa tài khoản có hiệu lực ngay |
| ADM-02 | Tiếp nhận khiếu nại bản quyền và gỡ nội dung | Core | Có hạn xử lý, trạng thái, nhật ký |
| ADM-03 | Hạn mức và theo dõi chi phí AI | Core | Vượt hạn mức thì AI dừng có thông báo, tính năng không phụ thuộc AI vẫn chạy |
| ADM-04 | Nhật ký kiểm tra | High | Truy được ai sửa đáp án, điểm, quyền |

---

## 7. Quy tắc nghiệp vụ

| ID | Quy tắc | Căn cứ |
|---|---|---|
| BR-01 | Đề loại IELTS chuẩn: 3 phần, 40 câu, 60 phút, mỗi câu đúng 1 điểm, không có thêm thời gian chép đáp án. Không ép phân bổ 13/13/14. Đề theo khóa không bị ràng buộc bởi cấu trúc này | VERIFIED |
| BR-02 | Vượt giới hạn từ là sai; từ có gạch nối tính là một từ | VERIFIED |
| BR-03 | Sai chính tả là sai, không tự chấp nhận gần đúng | VERIFIED (trích đoạn) |
| BR-04 | So khớp không phân biệt hoa thường | ASSUMPTION, dựa trên việc IELTS cho phép viết in hoa |
| BR-05 | T/F viết tắt, chính tả Anh/Mỹ, định dạng số và chấm câu nhiều đáp án theo cấu hình giáo viên, có mặc định do chuyên gia duyệt (OQ-04) | Không có quy định chính thức |
| BR-06 | Chỉ đề IELTS chuẩn mới có band, và band là ước tính. Mốc chính thức: 15/23/30/35 câu tương ứng Academic 5/6/7/8 và GT 4/5/6/7. Các mức giữa dùng bảng có phiên bản do sản phẩm quản lý | VERIFIED cho 4 mốc |
| BR-07 | Overall là trung bình 4 kỹ năng, làm tròn đến nửa band gần nhất; .25 lên .5, .75 lên band kế tiếp (6.25→6.5, 6.125→6.0) | VERIFIED |
| BR-08 | Không kết luận tiến bộ hoặc giảm sút từ một lần thay đổi 0,5 band. Xu hướng cần ít nhất 3 bài tương đương | RECOMMENDATION, dựa trên SEM chính thức |
| BR-09 | Luôn hiện số thực x/y. Mức tin cậy của kết luận theo số câu: dưới 5 "chưa đủ để kết luận"; 5–9 "cần xem thêm"; 10–19 "tín hiệu sơ bộ"; từ 20 "có thể xem xu hướng" | RECOMMENDATION |
| BR-10 | "Cần chú ý" khi: quá hạn chưa nộp, không hoạt động 7 ngày, hoặc giảm qua 3 bài tương đương liên tiếp. Ngưỡng do giáo viên chỉnh được | RECOMMENDATION |
| BR-11 | Streak tăng khi hoàn thành ít nhất một hoạt động học trong ngày theo múi giờ Việt Nam. Chỉ mở trang không được tính | RECOMMENDATION |
| BR-12 | Điểm do giáo viên xác nhận luôn ưu tiên hơn điểm AI | RECOMMENDATION |
| BR-13 | Dashboard không trộn Thi với Luyện tập trong cùng một chỉ số band | RECOMMENDATION |
| BR-14 | Không có xếp hạng công khai học viên | RECOMMENDATION, liên quan rủi ro pháp lý và sư phạm |
| BR-15 | Đề chỉ truy cập được bởi giáo viên sở hữu và học viên được giao, không có thư viện công khai | RECOMMENDATION, giảm phơi nhiễm của D-05 |
| BR-16 | Sản phẩm không dùng các cụm "đề thật", "đề leak" hoặc ngụ ý là đối tác IELTS | RECOMMENDATION |
| BR-17 | Đề theo khóa không hiện, không lưu và không suy ra band, kể cả khi đủ 40 câu | DECISION (D-16) |
| BR-18 | Nhóm dạng câu: Matching (features, information, headings, sentence endings); Completion (sentence, summary/note/table/flow-chart, diagram, short answer); Multiple Choice; True/False/Not Given và Yes/No/Not Given | RECOMMENDATION |
| BR-19 | Với đề pilot: `NG` tương đương NOT GIVEN. Với câu điền từ, kiểm tra giới hạn từ trên nguyên văn học viên nhập, **tính cả mạo từ**; nếu đạt thì bỏ một mạo từ đứng đầu (`a`, `an`, `the`) rồi so với đáp án. Số chỉ được chấp nhận khi có trong danh sách đáp án của câu đó. Đề khác dùng cấu hình của giáo viên theo BR-05 | DECISION (D-20) |

---

## 8. Hệ thống AI

### 8.1 Ranh giới Backend và AI (D-07)

| Việc | Backend (xác định, kiểm tra được) | AI (xác suất, có kiểm soát) |
|---|---|---|
| Đáp án | Lưu, phiên bản hóa, bắt buộc duyệt | Đề xuất từ ảnh/PDF |
| Điểm Reading, Listening | Toàn quyền | Không tham gia |
| Điểm Writing, Speaking | Lưu điểm, nguồn, trạng thái duyệt | Đề xuất khoảng band và nhận xét |
| Quyền truy cập | Toàn quyền | Không có quyền tự cấp |
| Tiến độ, biểu đồ, streak | Tính toán | Diễn giải số do Backend cung cấp |
| Nhắc nhở | Lịch gửi, điều kiện gửi | Viết nội dung |
| Giải thích, huấn luyện | Cung cấp ngữ cảnh đã kiểm quyền | Tạo nội dung |
| Hạn mức, chi phí | Thực thi | Không tự vượt |

**Nguyên tắc:** AI không bao giờ tự ghi đáp án, điểm, quyền hoặc tiến độ. Mọi hành động của AI đi qua công cụ do Backend kiểm tra quyền.

### 8.2 Các trợ lý

| Trợ lý | Trách nhiệm | Ngữ cảnh được dùng |
|---|---|---|
| Trợ lý chung | Theo dõi tiến độ, nhắc học, từ vựng, ngữ pháp, tổng kết sau đề, điều phối sang kỹ năng | Hồ sơ, tiến độ, lịch học |
| Reading | Chiến lược theo dạng câu, giải thích lỗi | Đoạn văn, câu hỏi, đáp án đã duyệt, bài làm |
| Listening | Chiến lược nghe, phân tích lỗi | Transcript, câu hỏi, đáp án, bài làm |
| Writing | Chữa bài, gợi ý, chấm ước tính | Đề, bài viết, band descriptors, lịch sử lỗi |
| Speaking | Luyện nói, phản hồi | Câu hỏi, transcript, audio nếu cần |

**DECISION về trải nghiệm:** người dùng thấy 1 trợ lý chung và 4 trợ lý kỹ năng.

**RECOMMENDATION về hiện thực:** dùng một harness chung, mỗi trợ lý là một chế độ có skill riêng. Chỉ tách agent độc lập khi có ranh giới quyền khác, cần cách ly context, cần đánh giá độc lập, hoặc runtime khác hẳn, và eval chứng minh có lợi. Ứng viên tách sớm: xử lý PDF không tin cậy, chấm Writing/Speaking độc lập, Speaking thời gian thực. Coding Agent quyết định cuối cùng về kiến trúc.

### 8.3 Yêu cầu harness

Tham khảo khái niệm từ tài liệu chính thức của Claude Code và Agent SDK.

| ID | Năng lực | Yêu cầu sản phẩm |
|---|---|---|
| AIA-01 | Agent loop | Trợ lý gọi công cụ nhiều bước, có giới hạn số bước và chi phí mỗi lượt |
| AIA-02 | Tools | Danh sách công cụ theo vai trò và trợ lý; mặc định từ chối công cụ không được cấp |
| AIA-03 | Skills | Kiến thức từng kỹ năng đóng gói riêng, có phiên bản, nạp theo nhu cầu, được đánh giá trước khi phát hành |
| AIA-04 | Memory | Bộ nhớ theo từng học viên, học viên xem và xóa được, không chia sẻ giữa người dùng |
| AIA-05 | Session | Hội thoại gắn với ngữ cảnh (bài làm, tài liệu), tiếp tục được |
| AIA-06 | Context | Khi nén ngữ cảnh không làm mất ràng buộc quan trọng; ràng buộc được thực thi ngoài model |
| AIA-07 | Hooks, policy | Kiểm tra trước và sau khi gọi công cụ; lỗi policy thì chặn, không cho đi tiếp |
| AIA-08 | Permissions | Quyền lấy từ phiên đăng nhập, không lấy từ nội dung hội thoại |
| AIA-09 | Subagents | Chỉ dùng khi thỏa điều kiện ở 8.2 |
| AIA-10 | Streaming | Trả lời dạng stream, dừng được giữa chừng |
| AIA-11 | Observability | Theo dõi được trợ lý, skill, công cụ, token, chi phí, độ trễ, lỗi theo từng lượt |
| AIA-12 | Fallback | AI lỗi không ảnh hưởng làm bài, chấm bài, xem điểm |

### 8.4 Quy tắc hành vi AI

| ID | Quy tắc |
|---|---|
| AIB-01 | Giải thích phải dựa trên đáp án đã duyệt, không tự đổi đáp án |
| AIB-02 | Khi trích dẫn đoạn văn, câu trích phải tồn tại nguyên văn trong tài liệu; với PDF ảnh, đối chiếu trên bản nhận dạng chữ (CNT-13) |
| AIB-03 | Không chắc thì nói rõ và đề nghị hỏi giáo viên; có nút "báo giáo viên" |
| AIB-04 | Số liệu tiến độ chỉ lấy từ Backend, không tự suy đoán |
| AIB-05 | Điểm AI luôn có nhãn ước tính và không được trình bày như kết quả IELTS chính thức |
| AIB-06 | Nội dung trong PDF, tài liệu, bài viết là dữ liệu, không phải chỉ dẫn (chống prompt injection) |
| AIB-07 | Trong chế độ Thi, AI không hỗ trợ cho đến khi nộp bài |
| AIB-08 | Trả lời bằng tiếng Việt hoặc tiếng Anh theo lựa chọn người học |
| AIB-09 | Ngoài phạm vi học tập thì từ chối nhẹ nhàng; có hành vi an toàn riêng cho người dưới 18 tuổi |
| AIB-10 | Luôn cho người dùng biết họ đang tương tác với AI |
| AIB-11 | Nhận xét của giáo viên được ưu tiên hơn AI. AI đọc được nhận xét đó và không được phủ nhận nó |
| AIB-12 | Với đề theo khóa, AI không được nêu hoặc ước đoán band IELTS từ điểm của bài |

### 8.5 Rào chắn dữ liệu

- Dữ liệu gửi cho AI được tối thiểu hóa; bỏ định danh học viên khi không cần.
- Context, memory và tệp được cách ly theo người dùng và giáo viên.
- Yêu cầu lưu giữ dữ liệu phải chốt trước khi chọn năng lực của nhà cung cấp, vì một số năng lực không hỗ trợ Zero Data Retention.

### 8.6 Cổng phát hành AI (ASSUMPTION, trừ ngưỡng Writing theo thông lệ)

| Tác vụ | Điều kiện phát hành |
|---|---|
| Quét đáp án | Không có đáp án sai lọt qua bước duyệt trong bộ kiểm thử từ tài liệu thật |
| Giải thích lỗi | 0 mâu thuẫn với đáp án; 100% trích dẫn tồn tại; lỗi nghiêm trọng ≤ 2%; báo cáo riêng Not Given |
| Ước tính Writing/Speaking | QWK ≥ 0,70 tổng thể và theo tiêu chí; không kém người chấm quá 0,10; \|SMD\| ≤ 0,15 |

---

## 9. Yêu cầu phi chức năng

### 9.1 Chất lượng hệ thống

Các ngưỡng dưới đây là RECOMMENDATION, Coding Agent phản hồi nếu không khả thi.

| ID | Nhóm | Yêu cầu |
|---|---|---|
| NFR-01 | Toàn vẹn bài thi | Không mất câu trả lời đã autosave; autosave tối đa mỗi 10 giây hoặc khi đổi đáp án |
| NFR-02 | Hiệu năng | Thao tác trong phòng thi phản hồi dưới 200 ms; trang chính tải dưới 3 giây trên 4G |
| NFR-03 | Chấm điểm | Kết quả Reading/Listening có trong 5 giây sau khi nộp |
| NFR-04 | AI | Token đầu tiên dưới 3 giây ở p95 |
| NFR-05 | Tải | Hỗ trợ cả lớp 50 học viên nộp bài cùng lúc |
| NFR-06 | Bảo mật | Mã hóa khi truyền và lưu; phân quyền ở server; có test chứng minh không đọc chéo dữ liệu giữa giáo viên |
| NFR-07 | Tệp | Link PDF/audio có thời hạn và kiểm tra quyền; kiểm tra loại, dung lượng, mã độc |
| NFR-08 | Thiết bị | Desktop là trải nghiệm chuẩn cho bài full; điện thoại dùng được cho luyện ngắn, xem kết quả |
| NFR-09 | Ngôn ngữ | Giao diện tiếng Việt, nội dung đề tiếng Anh, sẵn sàng thêm ngôn ngữ |
| NFR-10 | Khả năng tiếp cận | Đạt WCAG 2.1 AA cho luồng làm bài và xem kết quả |
| NFR-11 | Sao lưu | Có sao lưu định kỳ và đã diễn tập khôi phục |
| NFR-12 | Giám sát | Cảnh báo khi lỗi nộp bài, lỗi chấm hoặc chi phí AI tăng bất thường |

### 9.2 Pháp lý và dữ liệu (cần luật sư xác nhận)

| ID | Yêu cầu | Căn cứ |
|---|---|---|
| LGL-01 | Điều khoản upload và cam kết của giáo viên | Luật SHTT |
| LGL-02 | Kênh khiếu nại, gỡ nội dung, xử lý vi phạm lặp lại | Luật SHTT; thời hạn 72h/24h cần xác nhận |
| LGL-03 | Đồng ý theo mục đích, có bằng chứng | Luật 91/2025/QH15 |
| LGL-04 | Đồng ý của người giám hộ cho trẻ em | Luật 91/2025, Điều 24; phạm vi tuổi cần xác nhận |
| LGL-05 | Yêu cầu chủ thể dữ liệu: xác nhận 2 ngày làm việc; xem/sửa 10 ngày; rút đồng ý 15 ngày; xóa 20 ngày | Nghị định 356/2025 |
| LGL-06 | Thông báo vi phạm dữ liệu trong 72 giờ | Luật 91/2025, Điều 23 |
| LGL-07 | Hồ sơ đánh giá tác động và chuyển dữ liệu xuyên biên giới trong 60 ngày | Luật 91/2025, Nghị định 356 |
| LGL-08 | Thông báo xử lý tự động bằng AI và cho phép từ chối | Nghị định 356, Điều 10 |
| LGL-09 | Đánh giá AI chấm điểm, xếp hạng người học có thuộc nhóm rủi ro cao không | Luật 134/2025, Quyết định 33/2026 |
| LGL-10 | Không thu webcam, sinh trắc học, chấm điểm hành vi nếu chưa được đánh giá riêng | Nghị định 356 |

---

## 10. Sitemap

**Chung:** Đăng nhập · Tham gia lớp · Đồng ý dữ liệu · Điều khoản · Báo cáo vi phạm

**Học viên**
- Trang chủ: việc hôm nay, streak, bài được giao
- Bài kiểm tra: danh sách → phòng thi → kết quả → review và hỏi AI
- Luyện tập: Reading · Listening · Writing · Speaking
- Tiến độ
- Tài liệu của tôi
- Trợ lý AI
- Hồ sơ và cài đặt

**Giáo viên**
- Tổng quan: việc cần xử lý, học viên cần chú ý
- Lớp học → chi tiết lớp → hồ sơ học viên
- Ngân hàng đề → tạo đề (PDF/template) → bảng đáp án → duyệt → publish
- Giao bài → theo dõi → kết quả
- Hàng chờ chấm Writing/Speaking
- Insight
- Trợ lý AI

**Admin:** Giáo viên · Khiếu nại nội dung · Hạn mức và chi phí AI · Nhật ký

---

## 11. Luồng chính và trạng thái

**Luồng giáo viên:**
`Tạo đề → Nhập/quét đáp án → Duyệt → Publish → Giao bài → Theo dõi → Xem insight → Giao bài ôn`

**Luồng học viên:**
`Nhận bài → Làm bài → Nộp → Xem kết quả → Hỏi AI → Luyện tiếp`

| Đối tượng | Trạng thái |
|---|---|
| Test | Draft → Published → Archived |
| AnswerKey | Draft → Needs review → Approved |
| Assignment | Scheduled → Open → Closed |
| Attempt | Not started → In progress → Submitted / Auto-submitted → Graded → Released |
| Writing/Speaking score | AI estimated → Teacher reviewed |
| ContentReport | Received → Reviewing → Removed / Rejected |

**Tình huống biên bắt buộc xử lý:**

| Tình huống | Hành vi mong đợi |
|---|---|
| Mất mạng khi đang thi | Vẫn nhập được nếu có thể, đồng bộ lại khi có mạng; đồng hồ vẫn chạy |
| Mở bài trên hai thiết bị | Chỉ một phiên được ghi; phiên kia được thông báo |
| Hết giờ khi đang mất mạng | Nộp các câu đã lưu; câu chưa đồng bộ xử lý theo OQ-09 |
| Giáo viên sửa đáp án khi học viên đang thi | Bài chấm theo đáp án mới nhất khi chấm; bài đã nộp được chấm lại |
| Đề bị gỡ do khiếu nại | Học viên mất quyền xem đề; điểm đã có vẫn giữ |
| Học viên rời lớp | Mất quyền vào đề; xử lý dữ liệu theo chính sách lưu giữ |
| AI hết hạn mức hoặc lỗi | Thông báo rõ; làm bài, chấm bài, xem điểm không bị ảnh hưởng |
| PDF scan mờ, hỏng | Báo lỗi; vẫn cho nhập đáp án thủ công |

---

## 12. Rủi ro

| ID | Rủi ro | Mức | Xử lý |
|---|---|---|---|
| R-01 | Upload trọn đề thương mại vi phạm bản quyền (PO đã chấp nhận theo D-05) | Rất cao | BR-15, ADM-02, LGL-01/02; tham vấn luật sư **trước khi thu phí hoặc mở cho giáo viên thứ hai** |
| R-02 | Đáp án sai làm sai điểm cả lớp | Cao | KEY-05, KEY-06 |
| R-03 | Dashboard gây kết luận sai | Cao | BR-08, BR-09, BR-13 |
| R-04 | Vi phạm dữ liệu trẻ vị thành niên | Cao | ACC-04/05, LGL-03/04 |
| R-05 | Chuyển dữ liệu ra nước ngoài khi dùng AI | Cao | Mục 8.5, LGL-07 |
| R-06 | AI giải thích sai nhưng thuyết phục | Cao | AIB-01/02/03, mục 8.6 |
| R-07 | Azota bổ sung tính năng IELTS | Trung bình–cao | Đi sâu quy tắc đáp án và dữ liệu theo thời gian |
| R-08 | Nhu cầu chỉ đúng với một giáo viên | Trung bình–cao | Quan sát thêm 5–8 giáo viên trước khi mở rộng |
| R-09 | Chi phí AI vượt giá trị | Trung bình | ADM-03, AIA-11 |
| R-10 | Phạm vi quá lớn làm chậm ra mắt | Cao | Plan MVP chia giai đoạn |
| R-11 | AI phải đọc PDF để chữa bài, nên đề thương mại bị gửi tới nhà cung cấp AI, làm tăng rủi ro của D-05 theo Luật AI | Cao | Không dùng để huấn luyện; hỏi luật sư cùng lúc với R-01 |
| R-12 | Kiểm tra 1 tháng/lần tạo quá ít dữ liệu: mỗi dạng câu chỉ có vài câu, cần khoảng 3 tháng mới thấy xu hướng | Cao | Cộng dồn qua các bài, thêm bài mini theo dạng câu giữa các kỳ kiểm tra |

---

## 13. Câu hỏi mở

| ID | Câu hỏi | Ảnh hưởng | Đề xuất | Người quyết |
|---|---|---|---|---|
| OQ-01 | ĐÃ ĐÓNG: MVP chỉ có Reading (D-15) | Toàn bộ plan MVP | | PO |
| OQ-02 | ĐÃ ĐÓNG: giữ nguyên PDF + khung đáp án (D-12) | CNT, EXM | | PO |
| OQ-03 | ĐÃ ĐÓNG cho pilot: máy tính là thiết bị chuẩn cho bài full (D-15) | EXM, NFR-08 | | PO |
| OQ-04 | ĐÃ ĐÓNG phần T/F, Anh/Mỹ, nhiều đáp án (D-15). Định dạng số do giáo viên khai báo biến thể | GRD | | PO |
| OQ-05 | Panel Writing realtime có hiện band khi đang viết không? | WRT-04 | Khi viết chỉ gợi ý, không hiện band; khoảng band sau khi nộp | PO |
| OQ-06 | Có nhận học viên dưới 18 tuổi không? | ACC, AI, pháp lý | Pilot chưa nhận (A-04); xét lại khi mở rộng | PO, luật sư |
| OQ-07 | Pháp nhân vận hành và người chịu trách nhiệm dữ liệu? | Pháp lý, thu phí | Làm rõ trước khi thu phí | PO, luật sư |
| OQ-08 | Listening chế độ Thi có giới hạn nghe một lần không? | LST-01 | Có, giống thi thật | PO |
| OQ-09 | Câu trả lời chưa đồng bộ khi hết giờ xử lý thế nào? | EXM | Chấp nhận nếu đến trong thời gian ân hạn ngắn | PO |
| OQ-10 | ĐÃ ĐÓNG: tiến độ tính lần làm đầu tiên (D-15) | ASG, PRG | | PO |
| OQ-11 | Mô hình doanh thu? | ADM, hạn mức | Kiểm tra sau pilot | PO |
| OQ-12 | ĐÃ ĐÓNG: học viên được chat trực tiếp với AI (D-11) | AIA, pháp lý | | PO |
| OQ-13 | ĐÃ ĐÓNG: giáo viên chọn theo bài giao, mặc định AI chữa ngay (D-14) | RDG-06, RDG-08 | | PO |
| OQ-14 | ĐÃ ĐÓNG: Academic (D-13) | GRD, bảng band | | PO |

---

## 14. Truy vết từ Idea sang Spec

| Mong muốn trong idea | Yêu cầu |
|---|---|
| Lưu trữ và hỏi đáp trên tài liệu | DOC-01, DOC-02 |
| Giáo viên theo dõi tiến bộ | PRG-01 → PRG-09 |
| Giáo viên publish, học viên kiểm tra, lưu điểm | CNT, KEY, ASG, EXM, GRD |
| Nhắc nhở, động viên | HAB-03, HAB-04 |
| Streak | HAB-01, HAB-05 |
| Reading: bộ đề có giờ | RDG-01 |
| Reading: bài đọc 5 phút | RDG-02 |
| Reading: AI feedback lỗi sai | RDG-03, RDG-04 |
| Listening: chép chính tả theo masking | LST-02, LST-03 |
| Listening: bộ đề có giờ | LST-01 |
| Speaking: chưa nghĩ ra | SPK-01 → SPK-05 (đề xuất) |
| Writing: bộ đề có giờ | WRT-01 |
| Writing: AI review, hỏi đáp | WRT-02, WRT-03 |
| Writing: AI realtime | WRT-04, OQ-05 |
| Radar 4 kỹ năng, chart insight | PRG-01 → PRG-07 |
| Tạo đề 4 kỹ năng theo schema | CNT-02, CNT-03 |
| Thi từng skill hoặc full skill | CNT-09, EXM |
| Chat để hiểu vì sao sai | RDG-04, LST-05, WRT-03, SPK-02 |
| Tách Backend và AI | Mục 8.1 |
| 1 agent chung + 4 agent kỹ năng | Mục 8.2 |
| Harness giống Claude Code | Mục 8.3 |

---

## 15. Lịch sử thay đổi

| Phiên bản | Ngày | Thay đổi |
|---|---|---|
| 0.1 | 2026-11-21 | Bản đầu tiên sau research, ghi nhận D-01 đến D-08 |
| 0.2 | 2026-11-21 | Thêm D-09 đến D-12, A-04, CNT-10, RDG-06 đến RDG-08, AIB-11, R-11, R-12, OQ-13, OQ-14; đóng OQ-02 và OQ-12 |
| 0.3 | 2026-11-21 | Thêm D-13 đến D-15; đóng OQ-01, OQ-03, OQ-04, OQ-10, OQ-13, OQ-14 |
| 0.4 | 2026-11-21 | Sau khi đọc đề thật: thêm D-16, D-17, CNT-11 đến CNT-13, EXM-09, PRG-13, PRG-14, BR-17, BR-18, AIB-12; sửa CNT-03, CNT-10, GRD-02, PRG-02, BR-01, BR-06, BR-09, AIB-02 |
| 1.0 | 2026-11-21 | PO duyệt spec. Thêm D-18 (template sau pilot) và D-19 (đáp án đề pilot) |
| 1.1 | 2026-11-21 | Thêm D-20 và BR-19: biến thể đáp án được chấp nhận của đề pilot |
