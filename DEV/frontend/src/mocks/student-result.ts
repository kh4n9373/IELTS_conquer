// shortcut: sample teacher comment and canned AI replies for the Result screen until teacher feedback and the review agent ship (autopilot 2026-12-15); replace with API queries.

import type { Copy } from '../locales/vi';

export const MOCK_TEACHER_NOTE = {
  teacher: 'Cô Lan',
  date: '14/12/2026',
  text: 'Phần True/False/Not Given còn nhầm FALSE với NOT GIVEN: chỉ chọn FALSE khi bài đọc nói ngược lại. Tuần này làm thêm 2 bài Matching Headings nhé.',
};

/** Canned answer built from the student's real wrong answers, so the sample stays tied to this attempt. */
export const cannedReview = (q: string, items: { number: number; key: string[]; correct: boolean }[], c: Copy['result']['canned']): string => {
  const wrong = items.filter((i) => !i.correct);
  if (!wrong.length) return c.noWrong;
  // Only numbers that are questions in this attempt count; "câu 99" or "band 7" fall through.
  const item = (q.match(/\d+/g) ?? []).map(Number).map((n) => items.find((i) => i.number === n)).find(Boolean);
  if (!item) return c.which(wrong.map((w) => w.number).join(', '));
  return item.correct ? c.correct(item.number) : c.answer(item.number, item.key.join(' / '));
};
