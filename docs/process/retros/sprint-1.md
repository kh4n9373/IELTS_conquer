# Retro Sprint 1

Hạn 2026-12-29, đóng 2026-12-24.

## Mục tiêu: đạt

- (1) Đang làm bài thì không chat được với AI: PR #75.
- (2) Lượt chat tính theo từng học viên, emoji không làm hỏng phiên chat: PR #76, #78.
- (3) S6, sửa đáp án rồi chấm lại, giữ lịch sử và nhận xét: PR #82.
- (4) Nhận xét và nguyên nhân lỗi từng câu, học viên thấy sau khi công bố: PR #85, #91, #94.
- e2e trên `main` ngày 2026-12-24: 42 qua, 1 bỏ qua, 0 lỗi.

## Trôi

- 14/14 issue đóng trước hạn 5 ngày.
- e2e từ đỏ thành xanh (#65), nên các PR sau thử được cả luồng trên trình duyệt.

## Vướng

- Các tính năng mới kéo theo lỗi khi mất mạng hoặc hai việc xảy ra cùng lúc: #80, #89, #90, #92, #93 sửa ngay trong Sprint; #83, #99, #101 còn mở.
- e2e vẫn chưa chạy trong CI (đề xuất 1 của Sprint 0 mới làm một nửa).
- Luật nghiệp vụ và SQL nằm chung trong route, một số luật bị lặp ở nhiều file. Đây là lý do có Sprint 2.

## Sửa quy trình (đề xuất, chờ CEO duyệt)

1. Spec của tính năng ghi dữ liệu phải có AC cho lúc mất câu trả lời của máy chủ và lúc hai người thao tác cùng lúc.
2. Cho e2e chạy trong CI, mỗi file một tiến trình để chạy song song được.
