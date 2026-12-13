

Tôi muốn xây dựng một trang web học tiếng anh, cụ thể là để chinh phục kỳ thi IELTS.


trang web này có mục đính chính là như sau:
- giúp học sinh lưu trữ và hỏi đáp với trợ lý trên tài liệu
- giúp giáo viên tracking được tiến bộ của học sinh (Cần break down)
- hỗ trợ kiểm tra: giáo viên publish tài liệu lên và học sinh làm bài kiểm tra, thấy được kết quả và lưu vào tiến độ điểm số.
- nhắc nhở học tập và động viên hàng ngày
- có chức năng giữ streak học tập 


Reading: 
- có bộ đề, có thể vào làm thử trong thời gian giới hạn
- có những 5-minutes reading passage, vào đọc và điền chỉ trong 1-3 câu hỏi để practice hàng ngày 
- sau khi làm một bài đọc có thể coi AI feedback/hỏi đáp về lỗi sai của mình


Listening:
- hỗ trợ nghe chép chính tả: độ khó tăng theo masking
- có bộ đề, vào làm với thời gian giới hạn

Speaking: chưa nghĩ ra

Writing: 
- có bộ đề, có thể làm thử trong thời gian giới hạn
- sau khi làm đề có thể có AI review/feedback/hỏi đáp về bài đọc
- có mode luyện tập: một đề cho trước, song song với việc viết thì sẽ có AI chấm điểm real time ngay bên panel bên cạnh, (realtime)


teacher:
- có thể tracking tiến bộ của học viên: radar map cho 4 kĩ năng
- có thể xem vài chart khác để ra được insight
- có thể tạo bài kiểm tra (cho cả 4 kĩ năng) tuân thủ theo schema cho trước

student: 
- dùng các feature cho 4 kĩ năng nói trên
- làm bài kiểm tra từng skill/full skill, sau mỗi bài kiểm tra có thể chat với chatbot để hiểu taị sao mình sai, sai ở đâu, phải improve ở đâu.


App này rất nhiều tính năng AI, vì vậy cần phải rạch ròi phần nào là Backend, phần nào là AI.

App sẽ gồm 4 agent:
- 1 agent hỏi đáp chung chung, con này chuyên về tracking tiến độ, nhắc nhở học tập, hỏi đáp từ vựng chung chung, giải thích ngữ pháp, từ vựng hữu dụng, review sau khi người dùng làm xong đề thi cho cả 4 kĩ năng,...
- 4 con agent cho từng kĩ năng:
    + reading
    + listening
    + writing
    ± speaking

mỗi con sẽ cần build skill riêng để chúng nó đóng vai giáo viên cho riêng kĩ năng đó (từ việc biết các tips của kĩ năng, chữa bài, suggestion, đề xuất quy tắc làm bài, hỏi đáp,...) 

và agent phải được build sao cho harness hiện đại giống như claude code. phải tham khảo doc official của claude code để tham khảo thiết kế agents.

