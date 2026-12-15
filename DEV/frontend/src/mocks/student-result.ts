// shortcut: sample teacher comment and canned AI replies for the Result screen until teacher feedback and the review agent ship (autopilot 2026-12-15); replace with API queries.

import type { Copy } from '../locales/vi';

export const MOCK_TEACHER_NOTE = {
  teacher: 'Cô Lan',
  date: '14/12/2026',
  text: 'Phần True/False/Not Given còn nhầm FALSE với NOT GIVEN: chỉ chọn FALSE khi bài đọc nói ngược lại. Tuần này làm thêm 2 bài Matching Headings nhé.',
};

/** Canned answer built from the student's real wrong answers, so the sample stays tied to this attempt. */
export const cannedReview = (q: string, wrong: { number: number; key: string[] }[], c: Copy['result']['canned']): string => {
  if (!wrong.length) return c.noWrong;
  const n = Number(q.match(/\d+/)?.[0]);
  if (Number.isNaN(n)) return c.which(wrong.map((w) => w.number).join(', '));
  const item = wrong.find((w) => w.number === n);
  return item ? c.answer(item.number, item.key.join(' / ')) : c.correct(n);
};
