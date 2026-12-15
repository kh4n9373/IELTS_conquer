// shortcut: sample data for the Analysis screen until the backend serves it (autopilot 2026-12-15); replace with API queries.

/** One attempt on a score line. Exam and Practice, and IELTS-standard and course tests, never share a line (BR-13, PRG-14). */
export type Attempt = { label: string; date: string; correct: number; total: number; band: number };

export const MOCK_TRACKS: { key: 'examIelts' | 'practiceIelts'; attempts: Attempt[] }[] = [
  {
    key: 'examIelts',
    attempts: [
      { label: 'Reading Test 1', date: '2026-11-02', correct: 24, total: 40, band: 6.0 },
      { label: 'Reading Test 2', date: '2026-11-20', correct: 27, total: 40, band: 6.5 },
      { label: 'Reading Test 3', date: '2026-12-08', correct: 30, total: 40, band: 7.0 },
    ],
  },
  {
    key: 'practiceIelts',
    attempts: [
      { label: 'Practice Set A', date: '2026-11-28', correct: 11, total: 14, band: 7.0 },
      { label: 'Practice Set B', date: '2026-12-10', correct: 9, total: 13, band: 6.5 },
    ],
  },
];

/** Exam-only Reading totals; the other skills have no data yet and must not be drawn as 0 (PRG-01). */
export const MOCK_SKILLS: { skill: 'reading' | 'listening' | 'writing' | 'speaking'; correct: number; total: number }[] = [
  { skill: 'reading', correct: 81, total: 120 },
  { skill: 'listening', correct: 0, total: 0 },
  { skill: 'writing', correct: 0, total: 0 },
  { skill: 'speaking', correct: 0, total: 0 },
];

export const MOCK_QUESTION_TYPES: { type: string; correct: number; total: number }[] = [
  { type: 'True / False / Not Given', correct: 22, total: 30 },
  { type: 'Matching Headings', correct: 9, total: 18 },
  { type: 'Sentence Completion', correct: 19, total: 24 },
  { type: 'Multiple Choice', correct: 14, total: 20 },
  { type: 'Summary Completion', correct: 5, total: 8 },
];

/** Course tests: score, percent correct and Unit progress only, no band (BR-17). */
export const MOCK_UNITS: { unit: string; done: number; tests: number; correct: number; total: number }[] = [
  { unit: 'Unit 1', done: 2, tests: 2, correct: 31, total: 40 },
  { unit: 'Unit 2', done: 2, tests: 3, correct: 22, total: 33 },
  { unit: 'Unit 3', done: 1, tests: 3, correct: 8, total: 14 },
  { unit: 'Unit 4', done: 0, tests: 2, correct: 0, total: 0 },
];
