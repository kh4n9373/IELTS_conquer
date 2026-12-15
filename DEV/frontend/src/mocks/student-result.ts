// shortcut: sample teacher comment and canned AI replies for the Result screen until teacher feedback and the review agent ship (autopilot 2026-12-15); replace with API queries.

export const MOCK_TEACHER_NOTE = {
  teacher: 'Cô Lan',
  date: '14/12/2026',
  text: 'Phần True/False/Not Given còn nhầm FALSE với NOT GIVEN: chỉ chọn FALSE khi bài đọc nói ngược lại. Tuần này làm thêm 2 bài Matching Headings nhé.',
};

/** Canned answer built from the student's real wrong answers, so the sample stays tied to this attempt. */
export const cannedReview = (q: string, wrong: { number: number; key: string[] }[]): string => {
  const n = Number(q.match(/\d+/)?.[0]);
  const item = wrong.find((w) => w.number === n) ?? wrong[0];
  if (!item) return 'Bài này không có câu sai. Bạn có thể hỏi về cách làm nhanh hơn.';
  return `Câu ${item.number}: đáp án là ${item.key.join(' / ')}. Tìm câu trong bài đọc chứa từ khóa của câu hỏi rồi so nghĩa từng vế. Đây là câu trả lời mẫu, chưa phải AI thật.`;
};
