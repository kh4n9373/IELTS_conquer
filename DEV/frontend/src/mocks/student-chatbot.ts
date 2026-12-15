// shortcut: sample Projects, sources and sample sessions for Chatbot until the backend and RAG ship (autopilot 2026-12-15); replace with API queries.

/** SF-03: a Project draws on personal files, teacher-shared files and submitted work. */
export type SourceKind = 'own' | 'teacher' | 'submitted';
/** `locked`: an exam not yet submitted, so it cannot be selected (screen 5). */
export type Source = { id: string; title: string; kind: SourceKind; locked?: boolean };
/** A cited passage: `quote` is the highlighted sentence, `before`/`after` its context. */
export type Cite = { source: string; where: string; label: string; before: string; quote: string; after: string };
/** `failed`: an error notice shown in the chat, never sent back to the LLM as history. `sample`: canned, not from the LLM. */
export type Turn = { from: 'me' | 'ai'; text: string; cites?: Cite[]; failed?: boolean; sample?: boolean };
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
      { id: 's3', title: 'Mock Test 2 · Reading', kind: 'submitted' },
      { id: 's4', title: 'Mock Test 3 · Reading', kind: 'submitted', locked: true },
    ],
    sessions: [
      {
        id: 'c1',
        title: 'Vì sao câu 2 là FALSE?',
        turns: [
          { from: 'me', text: 'Vì sao câu "Most bike-share trips replace a car journey" là FALSE?' },
          {
            from: 'ai',
            sample: true,
            text: 'Đoạn C nói chuyến đi "often replace a bus journey rather than a car journey", tức là **ngược** với câu hỏi, nên đáp án là **FALSE** chứ không phải NOT GIVEN.',
            cites: [
              {
                source: 's1', where: 'Đoạn C · trang 2', label: 'City Bicycle · đoạn C',
                before: 'C  Planners hoped the schemes would take drivers off the road. In practice the picture is more mixed. Surveys in three cities found that bike-share trips ',
                quote: 'often replace a bus journey rather than a car journey', after: ', and a smaller share replace walking.',
              },
              { source: 's3', where: 'Câu 2 · bạn chọn NOT GIVEN, đáp án FALSE', label: 'Mock Test 2 · câu 2', before: '2  ', quote: 'Most bike-share trips replace a car journey.', after: '  TRUE / FALSE / NOT GIVEN' },
            ],
          },
        ],
      },
      { id: 'c2', title: 'Từ vựng chủ đề giao thông', turns: [] },
    ],
  },
  { id: 'writing-task-2', name: 'Writing Task 2 · ý tưởng', updated: '10/12/2026', sources: [], sessions: [] },
];
