# Sửa đáp án và chấm lại trong một giao dịch

Khi giáo viên sửa đáp án, phiên bản đáp án mới và kết quả chấm lại của mọi lượt làm đã chốt được ghi trong cùng một giao dịch: được hết hoặc không gì cả. DDD thường khuyên cập nhật mỗi aggregate một giao dịch và nối bằng event, nhưng như vậy sẽ có lúc điểm cũ đi với đáp án mới, tức là sai điểm.

## Hệ quả

- Giao dịch giữ khóa của Đề suốt thời gian chấm lại; lượt nộp cùng lúc phải chờ rồi được chấm theo đáp án mới.
- Thao tác này cần hai kết nối database và phải lấy kết nối thứ hai trước khi khóa, nếu không có thể chờ nhau mãi.
- Chỉ xem lại quyết định này khi số lượt làm của một Đề lớn tới mức việc chờ trở nên khó chịu.
