// shortcut: sample data for the student home until the backend serves it (autopilot 2026-12-15); replace with API queries.
export const MOCK_TODAY: { kind: 'assignment' | 'practice'; title: string; minutes: number }[] = [
  { kind: 'assignment', title: 'Unit 3 · Reading Test 2', minutes: 60 },
  { kind: 'practice', title: 'True / False / Not Given', minutes: 15 },
];

export const MOCK_LATEST_ASSIGNMENT = {
  title: 'Unit 3 · Reading Test 2',
  className: 'IELTS 6.5 · K12',
  due: '2026-12-18',
};
