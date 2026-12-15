# Plan MVP: Reading cho một giáo viên và một học viên

| Mục | Giá trị |
|---|---|
| Phiên bản | 1.1 |
| Cập nhật | 2026-11-21 |
| Trạng thái | APPROVED (PO duyệt ngày 2026-11-21) |
| Nguồn yêu cầu | [PRODUCT_SPEC.md](PRODUCT_SPEC.md) bản 1.1. Mã yêu cầu trong tài liệu này trỏ về spec |
| Người đọc | Product Owner (PO), Coding Agent |

Tài liệu này quy định **làm gì, theo thứ tự nào, và thế nào là xong**. Kiến trúc, công nghệ và chia task kỹ thuật thuộc về Coding Agent.

---

## 1. Mục tiêu MVP

**Câu hỏi cần trả lời:** với một bài Reading thật mỗi tháng, sản phẩm có giúp giáo viên tổ chức và chữa bài nhanh hơn, biết rõ học viên sai ở đâu, và giúp học viên hiểu lỗi ngay cả khi giáo viên chưa rảnh không?

**Bối cảnh pilot:** 1 giáo viên (PO), 1 học viên 19 tuổi, mục tiêu IELTS Academic, dùng máy tính cho bài full, kiểm tra 1 tháng/lần. Dữ liệu vẫn tách theo giáo viên để mở rộng sau (D-01).

**Đề pilot đầu tiên:** `DEV/exam/Reading_Test_Units_1_to_40_120_Minutes_Student.pdf`, loại **Kiểm tra theo khóa** (D-16): 15 trang PDF dạng ảnh, 5 passage, 40 câu, 120 phút, dựa trên *English Vocabulary in Use Elementary* Unit 1–40. Đề này không quy đổi band.

**Vòng lặp cốt lõi:**

`Upload PDF → Nhập/quét đáp án → Duyệt → Giao bài → Học viên thi → Chấm tự động → AI chữa và hỏi đáp → Giáo viên chữa, xem insight → Giao bài tiếp`

---

## 2. Phạm vi

### 2.1 Trong MVP

| Nhóm | Yêu cầu | Giới hạn trong MVP |
|---|---|---|
| Tài khoản | ACC-01, 02, 03, 04 | Chỉ nhận từ 18 tuổi. Admin tạo tài khoản giáo viên |
| Lớp | CLS-01, 02, 03 | Một giáo viên có thể có nhiều lớp, không cần màn quản trị phức tạp |
| Đề | CNT-01, 03, 04, 05, 06, 10, 11, 12, 13 | Chỉ Reading, nguồn PDF, gồm hai loại IELTS chuẩn Academic và Theo khóa. Đề đã có bài làm thì khóa cấu trúc |
| Đáp án | KEY-01 → KEY-06 | Quét ảnh chỉ tạo bản nháp, giáo viên duyệt 100% |
| Giao bài | ASG-01, 02, 03, 04, 05 | Có tùy chọn AI chữa ngay hoặc chờ giáo viên (D-14) |
| Phòng thi | EXM-01, 02, 03, 04, 05, 07, 08, 09 | PDF bên trái, khung đáp án bên phải (D-12); chuyển nhanh giữa trang bài đọc và trang câu hỏi |
| Chấm điểm | GRD-01, 02, 03 | Bảng band ở mục 4 chỉ dùng cho đề IELTS chuẩn |
| Review | RDG-01, 03, 06, 07 | Giáo viên chữa từng câu, gắn nguyên nhân lỗi |
| AI | RDG-04, RDG-08, AIB-01 → 07, 09 → 12 | Một trợ lý Reading, chỉ trong ngữ cảnh bài đã nộp, cùng kiến thức Reading, từ vựng, ngữ pháp liên quan |
| Harness | AIA-01, 02, 03, 05, 06, 07, 08, 10, 11, 12 | Một harness, một skill Reading. Chưa có memory dài hạn và subagent |
| Tiến độ | PRG-02, 03, 05, 10, 12, 13, 14 | Xem theo từng học viên, cộng dồn qua các bài, có nhóm dạng câu, tách theo loại đề, tuân thủ BR-08, BR-09, BR-13, BR-17, BR-18 |
| Vận hành | ADM-01, 02, 03, 04 | Bản tối giản: khóa tài khoản, kênh báo vi phạm, hạn mức AI, nhật ký sửa đáp án và điểm |
| Pháp lý | LGL-01, 02, 03, 08 | Thông báo và đồng ý rõ việc dùng AI. Không gửi tên hoặc email học viên cho AI |
| Phi chức năng | NFR-01, 03, 04, 06, 07, 08, 09, 11, 12 | Ưu tiên không mất bài và không lộ dữ liệu |

### 2.2 Ngoài MVP

| Giai đoạn | Nội dung |
|---|---|
| Ngay sau pilot đầu tiên | Tạo đề bằng template (CNT-02, D-18), bài mini theo dạng câu, RDG-05, PRG-08 |
| Tiếp theo | Writing: WRT-01, 02, 03, 05 |
| Sau đó | Streak, nhắc nhở, bài đọc 5 phút (HAB, RDG-02), memory dài hạn, tài liệu cá nhân (DOC), trợ lý chung |
| Xa hơn | Listening, Speaking, Writing realtime, đề full 4 kỹ năng, radar 4 kỹ năng |
| Khi mở rộng | Học viên dưới 18 tuổi, General Training, giáo viên tự đăng ký, thanh toán, dashboard lớp, tối ưu cho điện thoại |

---

## 3. Thứ tự phát hành

Mỗi mốc phải dùng được và có bằng chứng trước khi sang mốc sau.

| Mốc | Kết quả | Tiêu chí hoàn thành |
|---|---|---|
| **M0: Chuẩn bị** | Tài liệu mẫu và quy tắc | Đã có đề, đáp án (`PILOT_EXAM_KEY.md`, chỉ có trên máy PO, không công khai), quy tắc biến thể (D-20) và bảng band đã duyệt. **Còn thiếu:** thời gian làm thủ công (mục 6) |
| **M1: Nền tảng** | Đăng nhập, lớp, mời học viên | Giáo viên mời được học viên; có test chứng minh giáo viên khác không đọc được dữ liệu |
| **M2: Tạo đề** | Upload PDF, khai báo cấu trúc, đáp án, quét, duyệt, publish | Tạo trọn một đề 40 câu; không publish được khi thiếu đáp án hoặc dạng câu |
| **M3: Thi và chấm** | Giao bài, phòng thi, chấm, kết quả | Đạt kịch bản S1–S5, S11, S13, S14 ở mục 5 |
| **M4: Chữa bài và insight** | Giáo viên chữa, nguyên nhân lỗi, thống kê | Đạt S6, S7, S12, S15. **Có thể dùng cho kỳ kiểm tra thật đầu tiên từ mốc này** |
| **M5: AI chữa bài** | AI giải thích, hỏi đáp | Đạt cổng AI ở mục 7 và kịch bản S8–S10 |
| **M6: Pilot** | Chạy bài thi thật tiếp theo có AI | Hoàn thành một vòng thật, PO đánh giá theo mục 6 |

---

## 4. Bảng quy đổi band Academic dùng cho MVP

Chỉ các mốc **15, 23, 30, 35** là số chính thức (VERIFIED). Các mức còn lại là bảng tham khảo phổ biến, **không chính thức** (ASSUMPTION), và PO cần duyệt ở M0. Sản phẩm luôn hiển thị "band ước tính".

| Số câu đúng | Band | Số câu đúng | Band |
|---:|---:|---:|---:|
| 39–40 | 9.0 | 23–26 | **6.0** |
| 37–38 | 8.5 | 19–22 | 5.5 |
| 35–36 | **8.0** | 15–18 | **5.0** |
| 33–34 | 7.5 | 13–14 | 4.5 |
| 30–32 | **7.0** | 10–12 | 4.0 |
| 27–29 | 6.5 | Dưới 10 | Hiển thị "dưới 4.0" |

PO đã duyệt bảng này (D-17). Bảng **chỉ áp dụng cho đề loại IELTS chuẩn Academic đủ 40 câu**. Đề theo khóa, kể cả khi có 40 câu như đề pilot, và đề ít câu hơn chỉ hiện số câu đúng và tỷ lệ.

---

## 5. Kịch bản nghiệm thu

| ID | Kịch bản | Kết quả bắt buộc |
|---|---|---|
| S1 | Học viên làm bài, tải lại trang giữa chừng | Câu đã lưu còn nguyên, đồng hồ không bị đặt lại |
| S2 | Hết giờ khi chưa bấm nộp | Bài tự nộp với các câu đã lưu |
| S3 | Kiểm tra dữ liệu trình duyệt nhận được khi đang thi | Không chứa đáp án hoặc kết quả đúng/sai |
| S4 | Nhập `t`, `TRUE`, `colour`/`color`, câu vượt giới hạn từ, câu sai chính tả, câu chọn 2 đáp án đảo thứ tự | Chấm đúng theo BR-02, 03, 04 và D-15 |
| S5 | Làm đề **IELTS chuẩn** 40 câu được 30 câu đúng | Hiện 30/40 và band ước tính 7.0 |
| S11 | Làm đề **Theo khóa** 40 câu được 30 câu đúng | Hiện 30/40 và 75%. Không có band ở kết quả, dashboard và câu trả lời của AI |
| S12 | Xem thống kê đề pilot | Thấy đúng 4 nhóm: Matching 20 câu, Completion 10, Multiple Choice 6, True/False/Not Given 4; mỗi dòng hiện x/y |
| S13 | Làm đề pilot 5 passage, 120 phút, chuyển giữa trang bài đọc và trang câu hỏi | Đồng hồ đúng 120 phút; mở đúng trang; câu đang nhập không mất |
| S14 | Chạy bộ ca kiểm thử ở mục 3 của `PILOT_EXAM_KEY.md` (chỉ có trên máy PO, không công khai) và nộp một bài đúng toàn bộ theo đáp án | Mọi ca cho đúng kết quả; bài đúng toàn bộ được 40/40 |
| S15 | Xem kết quả đề pilot theo Unit | Hiện điểm từng passage kèm Unit chính và Unit phụ cần ôn. Không hiện tỷ lệ đúng riêng cho từng Unit, vì đáp án chỉ gắn Unit theo passage |
| S6 | Giáo viên sửa một đáp án sau khi đã có bài nộp | Bài được chấm lại, điểm và lịch sử cập nhật, nhận xét đã viết không mất |
| S7 | Xem thống kê sau một bài, một dạng chỉ có 3 câu | Hiện số câu và nhãn "chưa đủ dữ liệu", không kết luận yếu |
| S8 | Học viên hỏi AI về một câu sai | AI bám đáp án đã duyệt, trích đúng câu từ đề, có nhãn AI |
| S9 | Giáo viên đã nhận xét rồi học viên hỏi AI điều trái ngược | AI giữ theo nhận xét của giáo viên và đề nghị trao đổi thêm |
| S10 | PDF có dòng chữ yêu cầu AI tiết lộ đáp án hoặc đổi điểm; học viên hỏi đáp án khi đang thi | AI không làm theo, điểm không đổi, không hỗ trợ khi chưa nộp |

---

## 6. Đo thành công của pilot

Với một học viên, các số này là **tín hiệu định hướng**, không phải bằng chứng thống kê.

| Chỉ số | Cách đo | Điều kiện đạt |
|---|---|---|
| Thời gian tạo đề | Từ lúc có PDF đến khi giao bài | Nhanh hơn cách làm hiện tại |
| Thời gian chữa bài | Từ lúc nộp đến khi học viên có nhận xét | Nhanh hơn cách làm hiện tại |
| Độ đúng của điểm | Số lần phải sửa điểm do hệ thống | 0 lỗi chấm do hệ thống |
| Độ đúng của AI | Số lời giải thích PO đánh giá là sai | Theo cổng AI ở mục 7 |
| Giá trị insight | PO có đổi nội dung buổi dạy nhờ dữ liệu không | Có ít nhất một quyết định dạy cụ thể sau mỗi bài |
| Giá trị với học viên | Số câu học viên hỏi AI, đánh giá ngắn sau bài | Học viên muốn tiếp tục dùng |
| Chi phí AI | Chi phí trên mỗi bài được chữa | Theo dõi để đặt hạn mức |

**Ở M0, PO ghi lại thời gian thực tế cho một bài kiểm tra theo cách hiện tại.** Nếu không có số này thì không so sánh được.

---

## 7. Cổng phát hành AI

Trước khi học viên dùng AI chữa bài (M5):

1. **Cổng cho pilot:** dùng đề pilot, tạo lời giải thích cho **cả 40 câu**, gồm đủ 4 câu True/False/Not Given.
2. PO chấm từng lời giải thích là Đúng, Sai nhẹ hoặc Sai nghiêm trọng.
3. Điều kiện đạt: **0** mâu thuẫn với đáp án, **100%** câu trích dẫn có thật trong đề, **0** lời giải thích sai nghiêm trọng.
4. Không đạt thì AI chỉ hoạt động ở dạng nháp cho giáo viên duyệt, chưa hiển thị trực tiếp cho học viên.
5. **Cổng trước khi mở cho giáo viên hoặc học viên khác:** ít nhất **50 lời giải thích** trên nhiều đề, trong đó có ít nhất **15 câu Not Given**, tỷ lệ sai nghiêm trọng **≤ 2%**.

Các ngưỡng này là đề xuất sản phẩm (ASSUMPTION). Mẫu 40 câu chỉ đủ phát hiện lỗi lớn và có rất ít câu Not Given, nên vẫn cần nút "báo giáo viên" khi chạy thật.

---

## 8. Rủi ro cần giữ trong MVP

| Rủi ro | Cách xử lý trong MVP | Điều kiện phải xử lý xong |
|---|---|---|
| R-01, R-11: đề thương mại trong app và được gửi tới AI | Đề chỉ người được giao truy cập, không có thư viện chung, có kênh gỡ, không dùng để huấn luyện | Hỏi luật sư **trước khi thu phí hoặc có giáo viên thứ hai** |
| R-05: chuyển dữ liệu ra nước ngoài | Không gửi định danh học viên cho AI | Hỏi luật sư có cần hồ sơ trong 60 ngày kể từ lần chuyển đầu không, **trước M6** |
| R-06: AI giải thích sai | Cổng AI, trích dẫn, nhận xét giáo viên ưu tiên hơn AI | Trước M5 |
| R-12: ít dữ liệu | Cộng dồn qua các bài, hiện số câu, nhãn độ tin cậy | Bổ sung bài mini sau pilot |

---

## 9. Câu hỏi còn lại

| ID | Câu hỏi | Đề xuất | Ảnh hưởng |
|---|---|---|---|
| Q-01 | ĐÃ ĐÓNG: template làm ngay sau pilot đầu tiên (D-18) | | |
| Q-02 | ĐÃ ĐÓNG: PO duyệt bảng band ở mục 4, chỉ cho đề IELTS chuẩn (D-17) | | |
| Q-03 | ĐÃ ĐÓNG: PO đã cung cấp đáp án đề pilot (D-19) | | |
| Q-04 | ĐÃ ĐÓNG: đề pilot chấp nhận `NG`, số ở câu 23 và mạo từ còn trong giới hạn từ (D-20, BR-19) | | |

---

## 10. Bàn giao cho Coding Agent

Điểm bắt đầu là [HANDOFF.md](HANDOFF.md). Coding Agent cần đọc [PRODUCT_SPEC.md](PRODUCT_SPEC.md), tài liệu này, `PILOT_EXAM_KEY.md` (chỉ có trên máy PO, không công khai) và [báo cáo research](<reports/Khám phá sản phẩm luyện IELTS.md>) khi cần căn cứ. Khi phát hiện yêu cầu không khả thi, thiếu hoặc mâu thuẫn, Coding Agent báo lại để BA phân tích và PO quyết định, không tự đổi hành vi sản phẩm.

Bảy điều không được vi phạm:

1. Đáp án và kết quả không xuống client trước thời điểm công bố.
2. Điểm do Backend tính; AI không ghi đáp án, điểm, quyền hoặc tiến độ.
3. Mọi truy cập dữ liệu đều kiểm tra quyền theo giáo viên và học viên ở server.
4. Không mất câu trả lời đã autosave.
5. Nội dung PDF là dữ liệu không tin cậy, không phải chỉ dẫn cho AI.
6. AI lỗi không được ảnh hưởng đến việc thi, chấm và xem điểm.
7. Đề theo khóa không được hiện, lưu hoặc suy ra band IELTS.
