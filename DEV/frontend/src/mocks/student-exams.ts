// shortcut: sample data for the Exam page's Tự luyện and Revision tabs until self-practice and revision sets exist in the backend (autopilot 2026-12-15); replace with API queries.

/** Full Reading tests a student may take on their own. `kind` keeps IELTS-standard and course tests apart (PRG-14). */
export const MOCK_SELF_TESTS: { id: string; title: string; kind: 'ielts' | 'course'; questions: number; minutes: number }[] = [
  { id: 's1', title: 'Reading Test 1 · Urban Transport', kind: 'ielts', questions: 40, minutes: 60 },
  { id: 's2', title: 'Reading Test 2 · Ocean Science', kind: 'ielts', questions: 40, minutes: 60 },
  { id: 's3', title: 'Unit 3 Check · Matching Headings', kind: 'course', questions: 13, minutes: 20 },
];

/** Wrong answers from past attempts, gathered to redo. `correct/total` is the source attempt's score. */
export const MOCK_REVISION: { id: string; source: string; wrong: number; correct: number; total: number; types: string[] }[] = [
  { id: 'r1', source: 'Reading Test 1 · Urban Transport', wrong: 13, correct: 27, total: 40, types: ['True / False / Not Given', 'Matching'] },
  { id: 'r2', source: 'Unit 2 Check · Completion', wrong: 4, correct: 9, total: 13, types: ['Completion'] },
  { id: 'r3', source: 'Practice · Multiple Choice', wrong: 1, correct: 2, total: 3, types: ['Multiple Choice'] },
];
