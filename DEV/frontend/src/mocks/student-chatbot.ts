// shortcut: sample Projects, sources and canned AI replies for Chatbot until the backend and RAG ship (autopilot 2026-12-15); replace with API queries.

import type { Lang } from '../lib/i18n';

/** SF-03: a Project draws on personal files, teacher-shared files and submitted work. */
export type SourceKind = 'own' | 'teacher' | 'submitted';
/** `locked`: an exam not yet submitted, so it cannot be selected (screen 5). */
export type Source = { id: string; title: string; kind: SourceKind; locked?: boolean };
export type Turn = { from: 'me' | 'ai'; text: string; cites?: { source: string; where: string }[] };
export type Session = { id: string; title: string; turns: Turn[] };
export type Project = { id: string; name: string; updated: string; sources: Source[]; sessions: Session[] };

export const MOCK_PROJECTS: Project[] = [
  {
    id: 'reading-unit-3',
    name: 'Reading Unit 3: City transport',
    updated: '14/12/2026',
    sources: [
      { id: 's1', title: 'The Return of the City Bicycle.pdf', kind: 'teacher' },
      { id: 's2', title: 'Ghi chú từ vựng Unit 3.docx', kind: 'own' },
      { id: 's3', title: 'Mock Test 2 · Reading (đã nộp)', kind: 'submitted' },
      { id: 's4', title: 'Mock Test 3 · Reading (chưa nộp)', kind: 'submitted', locked: true },
    ],
    sessions: [
      {
        id: 'c1',
        title: 'Vì sao câu 2 là FALSE?',
        turns: [
          { from: 'me', text: 'Vì sao câu "Most bike-share trips replace a car journey" là FALSE?' },
          {
            from: 'ai',
            text: 'Đoạn C nói chuyến đi "often replace a bus journey rather than a car journey", tức là ngược với câu hỏi, nên đáp án là FALSE chứ không phải NOT GIVEN.',
            cites: [{ source: 's1', where: 'đoạn C' }, { source: 's3', where: 'câu 2' }],
          },
        ],
      },
      { id: 'c2', title: 'Từ vựng chủ đề giao thông', turns: [] },
    ],
  },
  { id: 'writing-task-2', name: 'Writing Task 2 · ý tưởng', updated: '10/12/2026', sources: [], sessions: [] },
];

/** Canned answer that cites only the sources the student selected. */
export const cannedReply = (selected: Source[], lang: Lang): Turn => ({
  from: 'ai',
  text: lang === 'vi'
    ? `Dựa trên ${selected.length} nguồn bạn chọn: ý chính nằm ở các đoạn được trích bên dưới. Đây là câu trả lời mẫu, chưa phải AI thật.`
    : `Based on the ${selected.length} sources you picked: the key points are in the passages cited below. This is a sample answer, not real AI yet.`,
  cites: selected.slice(0, 2).map((s, i) => ({ source: s.id, where: lang === 'vi' ? (i === 0 ? 'đoạn A' : 'trang 1') : (i === 0 ? 'paragraph A' : 'page 1') })),
});
