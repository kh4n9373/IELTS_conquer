// shortcut: sample data and canned agent replies for Practice until the backend and agent ship (autopilot 2026-12-15); replace with API queries.

export type PracticeType = 'matching' | 'completion' | 'mc' | 'tfng';

/** BR-18 question-type groups and the forms each group covers. */
export const MOCK_TYPES: { key: PracticeType; name: string; forms: string[]; questions: number; minutes: number }[] = [
  { key: 'matching', name: 'Matching', forms: ['Features', 'Information', 'Headings', 'Sentence endings'], questions: 3, minutes: 6 },
  { key: 'completion', name: 'Completion', forms: ['Sentence', 'Summary / note / table / flow-chart', 'Diagram', 'Short answer'], questions: 3, minutes: 6 },
  { key: 'mc', name: 'Multiple Choice', forms: ['One answer', 'Several answers'], questions: 3, minutes: 5 },
  { key: 'tfng', name: 'True / False / Not Given', forms: ['True / False / Not Given', 'Yes / No / Not Given'], questions: 4, minutes: 5 },
];

export const MOCK_PASSAGE = {
  title: 'The Return of the City Bicycle',
  paragraphs: [
    'A. In the 1960s, many European cities removed cycle lanes to make room for cars. By the 1990s, traffic jams and air pollution had pushed planners to look again at the bicycle as a serious way to move people.',
    'B. The first public bike-sharing schemes failed because bicycles were stolen within weeks. Later systems used docking stations and payment cards, so every bicycle could be traced to the last person who rode it.',
    'C. Today, the busiest schemes report that each bicycle is used up to ten times a day. Researchers note that most trips are shorter than three kilometres and often replace a bus journey rather than a car journey.',
    'D. Critics argue that the schemes mainly serve tourists and office workers in the city centre. Some cities have responded by placing stations near suburban train lines.',
  ],
};

export type PracticeQuestion = { n: number; prompt: string; options?: string[]; answer: string[]; hint: string; why: string };

const TFNG = ['TRUE', 'FALSE', 'NOT GIVEN'];

export const MOCK_QUESTIONS: Record<PracticeType, { instruction: string; questions: PracticeQuestion[] }> = {
  matching: {
    instruction: 'Which paragraph contains the following information? Choose A–D.',
    questions: [
      { n: 1, prompt: 'a reason early schemes did not succeed', options: ['A', 'B', 'C', 'D'], answer: ['B'], hint: 'Look for a paragraph about what went wrong at the start.', why: 'Paragraph B says early bicycles "were stolen within weeks".' },
      { n: 2, prompt: 'a criticism of who uses the schemes', options: ['A', 'B', 'C', 'D'], answer: ['D'], hint: 'Find the word "critics" or a similar idea.', why: 'Paragraph D: "Critics argue that the schemes mainly serve tourists and office workers".' },
      { n: 3, prompt: 'why planners became interested in cycling again', options: ['A', 'B', 'C', 'D'], answer: ['A'], hint: 'Which paragraph talks about problems caused by cars?', why: 'Paragraph A: traffic jams and pollution "pushed planners to look again at the bicycle".' },
    ],
  },
  completion: {
    instruction: 'Complete the sentences. Write NO MORE THAN TWO WORDS from the passage.',
    questions: [
      { n: 1, prompt: 'Later schemes used docking stations and ______.', answer: ['payment cards'], hint: 'What, besides docking stations, made bicycles traceable?', why: 'Paragraph B: "docking stations and payment cards".' },
      { n: 2, prompt: 'Most trips are shorter than three ______.', answer: ['kilometres', 'kilometers'], hint: 'The answer is a unit of distance.', why: 'Paragraph C: "shorter than three kilometres".' },
      { n: 3, prompt: 'Trips often replace a ______ journey.', answer: ['bus'], hint: 'The passage contrasts two kinds of journey.', why: 'Paragraph C: "replace a bus journey rather than a car journey".' },
    ],
  },
  mc: {
    instruction: 'Choose the correct letter, A, B, C or D.',
    questions: [
      { n: 1, prompt: 'Why did the first bike-sharing schemes fail?', options: ['A  Bicycles were too expensive', 'B  Bicycles were stolen', 'C  Nobody wanted to cycle', 'D  There were no cycle lanes'], answer: ['B  Bicycles were stolen'], hint: 'Paragraph B answers this directly.', why: 'Paragraph B: bicycles "were stolen within weeks".' },
      { n: 2, prompt: 'How many times a day is a bicycle used in the busiest schemes?', options: ['A  Up to three', 'B  Up to five', 'C  Up to ten', 'D  More than ten'], answer: ['C  Up to ten'], hint: 'Watch for "up to" in paragraph C.', why: 'Paragraph C: "used up to ten times a day".' },
      { n: 3, prompt: 'How have some cities answered the critics?', options: ['A  By lowering prices', 'B  By adding stations near suburban train lines', 'C  By banning tourists', 'D  By building more car parks'], answer: ['B  By adding stations near suburban train lines'], hint: 'Read the last sentence of paragraph D.', why: 'Paragraph D: "placing stations near suburban train lines".' },
    ],
  },
  tfng: {
    instruction: 'Do the statements agree with the passage? Choose TRUE, FALSE or NOT GIVEN.',
    questions: [
      { n: 1, prompt: 'Many European cities removed cycle lanes in the 1960s.', options: TFNG, answer: ['TRUE'], hint: 'Compare with the first sentence of paragraph A.', why: 'Paragraph A states this directly.' },
      { n: 2, prompt: 'Most bike-share trips replace a car journey.', options: TFNG, answer: ['FALSE'], hint: 'Paragraph C compares bus and car journeys.', why: 'Paragraph C says trips "often replace a bus journey rather than a car journey".' },
      { n: 3, prompt: 'Bike-sharing schemes make a profit.', options: TFNG, answer: ['NOT GIVEN'], hint: 'Does the passage talk about money earned?', why: 'The passage never mentions profit.' },
      { n: 4, prompt: 'Payment cards made it possible to trace each bicycle.', options: TFNG, answer: ['TRUE'], hint: 'Look at the end of paragraph B.', why: 'Paragraph B: "every bicycle could be traced to the last person who rode it".' },
    ],
  },
};
