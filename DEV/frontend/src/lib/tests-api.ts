import { api } from './api';

export type TestType = 'ielts_standard' | 'course';
export type SourceType = 'self_authored' | 'licensed' | 'commercial' | 'other';
export type Authoring = 'pdf' | 'manual';
export type TestStatus = 'draft' | 'published' | 'archived';

export const QUESTION_TYPES = [
  'matching_features',
  'matching_headings',
  'matching_information',
  'sentence_endings',
  'multiple_choice',
  'multiple_choice_multi',
  'tfng',
  'ynng',
  'table_completion',
  'note_completion',
  'summary_completion',
  'sentence_completion',
  'short_answer',
  'diagram_label',
] as const;
export type QuestionType = (typeof QUESTION_TYPES)[number];
export type QuestionGroup = 'matching' | 'completion' | 'multiple_choice' | 'tfng';

/** Mirrors the server's grouping. Only completion types carry a word limit. */
export const GROUP_OF: Record<QuestionType, QuestionGroup> = {
  matching_features: 'matching',
  matching_headings: 'matching',
  matching_information: 'matching',
  sentence_endings: 'matching',
  multiple_choice: 'multiple_choice',
  multiple_choice_multi: 'multiple_choice',
  tfng: 'tfng',
  ynng: 'tfng',
  table_completion: 'completion',
  note_completion: 'completion',
  summary_completion: 'completion',
  sentence_completion: 'completion',
  short_answer: 'completion',
  diagram_label: 'completion',
};

export type TestSummary = {
  id: string;
  title: string;
  authoring: Authoring;
  testType: TestType;
  sourceType: SourceType;
  status: TestStatus;
  durationMinutes: number;
  publishedAt: string | null;
  createdAt: string;
  /** Only in the list: OCR and question parsing still running. */
  processing?: boolean;
};

export type JobState = { state: 'queued' | 'running' | 'done' | 'failed'; errorCode: string | null };
export type SectionQuestion = { id: string; number: number; questionType: QuestionType; wordLimit: number | null; answerGroup?: number | null; prompt: string; options: string[] };
export type SectionRange = { from: number; to: number; questionType: QuestionType; wordLimit: number | null; answerGroup?: number | null };
export type Section = {
  id: string;
  position: number;
  title: string;
  body: string;
  suggestedMinutes: number | null;
  passagePages: number[];
  questionPages: number[];
  unitsPrimary: string[];
  unitsSecondary: string[];
  questions: SectionQuestion[];
  ranges: SectionRange[];
};
export type TestDetail = TestSummary & {
  studentPdf: { pageCount: number; hasTextLayer: boolean | null } | null;
  sections: Section[];
  ocr?: JobState | null;
};

export type KeyItem = {
  number: number;
  /** Its question. The number can be newer than the ones of the questions this page has. */
  questionId: string;
  answers: string[];
  origin: 'manual' | 'text_layer' | 'scan' | 'import';
  /** Why the AI was unsure, for imported answers. */
  note?: string | null;
  flagged: boolean;
  reviewed: boolean;
  sourcePage: number | null;
  /** [x0, y0, x1, y1] as fractions of the displayed page, origin top-left. */
  sourceBbox: number[] | null;
};
export type KeySourceInfo = { kind: 'key_source'; pageCount: number | null; hasTextLayer: boolean };
/** `revision` identifies the stored file. It is opaque and unrelated to where the file is kept. */
export type KeySource = KeySourceInfo & { revision: string };
export type KeyData = {
  version: number | null;
  approvedAt: string | null;
  items: KeyItem[];
  /** Goes up each time the key is changed outside the Questions step. */
  keyRevision: number;
  scan: JobState | null;
  source: KeySource | null;
};
/** An answer of the key page. `id` is its question, which may have another number by the time this arrives. */
export type KeyAnswer = { id: string; number: number; answers: string[] };
/** Save responses carry no file identity, so they must never replace the data from `getKey`. */
export type SavedKey = Pick<KeyData, 'version' | 'approvedAt' | 'items'>;
export type ImportCounts = { filled: number; flagged: number; kept: number; unmatched: number; conflicts: number[]; notes: KeyNote[]; unmatchedNumbers: number[] };
/** What a file import says about one question. `file`: what the file has for it. */
export type KeyNote = { number: number; reason: 'unfit' | 'too_long' | 'unsure' | 'blank' | 'kept' | 'conflict'; file: string[] };

export type CorrectionResult = { version: number; regraded: number; scoreChanged: number };
/** `band` is there only for tests with a band table. */
export type KeyScore = { correct: number; total: number; band?: string };
export type Correction = {
  version: number;
  approvedAt: string;
  questions: number[];
  regraded: number;
  scoreChanged: number;
  /** Only the attempts whose score changed. */
  attempts: {
    attemptId: string;
    studentName: string;
    assignmentId: string;
    assignmentTitle: string;
    assignmentOpensAt: string;
    attemptNumber: number;
    before: KeyScore;
    after: KeyScore;
  }[];
};
export type KeyHistory = { version: number | null; submittedAttempts: number; corrections: Correction[] };

/** When the teacher typed an answer: the page's count then, and the key revision it had last read. */
export type TypedAt = { number: number; revision: number };
export type StructureQuestion = {
  /** The stored question this one is, whatever its number is now; null for a new one. */
  id: string | null;
  number: number;
  questionType: QuestionType;
  wordLimit?: number;
  prompt: string;
  options: string[];
  answerGroup?: number;
  answers?: string[];
  /** Changed since the last save, typed on this visit and saved, or only opened. Only the first is reviewed by a save. */
  answerFrom?: 'typing' | 'typed' | 'stored';
  typedAt?: TypedAt;
  /** This page's own number for a new question, so a save sent twice does not make it twice. */
  uid?: number;
};
export type StructureSection = {
  title: string;
  suggestedMinutes: number | null;
  passagePages: number[];
  questionPages: number[];
  unitsPrimary: string[];
  unitsSecondary: string[];
  ranges: { from: number; to: number; questionType: QuestionType; wordLimit?: number; answerGroup?: number }[];
  body?: string;
  /** `answers` [] clears that question's answer; leaving it out keeps the key as it is. */
  questions?: StructureQuestion[];
};

/** `keptAnswers`: where the key holds another answer than the one sent. */
export type SavedStructure = TestDetail & { keptAnswers?: { number: number; answers: string[] }[] };

export type CreateTest = { title: string; sourceType: SourceType; testType: TestType; durationMinutes: number; authoring?: Authoring };

/** Tells the server which open page a change comes from and in which order, so an older one never undoes a newer one.
 * A reload goes on as the same page: a save from before it can still arrive. The numbers are stored only while no page
 * uses them, so a duplicated tab never shares them. */
const KEPT = 'panxg-editor-page';
const page = ((): { id: number; count: number } => {
  try {
    const kept = sessionStorage.getItem(KEPT);
    sessionStorage.removeItem(KEPT);
    if (kept) return JSON.parse(kept);
  } catch { /* Storage can be blocked: each load is then a page of its own. */ }
  return { id: Math.floor(Math.random() * Number.MAX_SAFE_INTEGER), count: 0 };
})();
addEventListener('pagehide', (e) => {
  if (e.persisted) return; // it may be shown again as it is
  try { sessionStorage.setItem(KEPT, JSON.stringify(page)); } catch { /* as above */ }
});
export const pageCount = () => page.count;
export const nextSave = () => ({ page: page.id, number: ++page.count });

const base = (id: string) => `/api/tests/${id}`;

export type ImportIssue = { code: string; path: string; number: number | null; message: string };
export type ImportReport = {
  ok: boolean;
  errors: ImportIssue[];
  warnings: ImportIssue[];
  summary: { title: string; testType: TestType; sections: number; questions: number; byType: Record<string, number>; uncertain: number } | null;
};

export const testsApi = {
  // Import from AI (panxg-exam/v1): appends questions to a manual draft.
  validateImport: (json: string) => api.post<ImportReport>('/api/tests/import/validate', { json }),
  importInto: (id: string, json: string) => api.post<TestDetail>(`/api/tests/${id}/import`, { json }),
  list: () => api.get<TestSummary[]>('/api/tests'),
  create: (body: CreateTest) => api.post<TestSummary>('/api/tests', body),
  get: (id: string) => api.get<TestDetail>(base(id)),
  update: (id: string, body: Partial<CreateTest>) => api.patch<TestSummary>(base(id), body),
  putStructure: (id: string, sections: StructureSection[], save: { page: number; number: number }) => api.put<SavedStructure>(`${base(id)}/structure`, { sections, save }),
  readiness: (id: string) => api.get<{ ready: boolean; blockers: string[] }>(`${base(id)}/readiness`),
  /** `process` is the teacher's consent to OCR the file and parse its questions. */
  uploadPdf: (id: string, file: File, process = false) =>
    api.upload<{ pageCount: number; hasTextLayer: boolean }>(`${base(id)}/pdf${process ? '?process=true' : ''}`, file),
  retryOcr: (id: string) => api.post<JobState>(`${base(id)}/ocr`),
  pdfUrl: (id: string) => api.get<{ url: string; expiresIn: number }>(`${base(id)}/pdf-url`),
  publish: (id: string) => api.post<TestSummary>(`${base(id)}/publish`),
  archive: (id: string) => api.post<TestSummary>(`${base(id)}/archive`),
  // Answer routes. Only the key editor may call these: preview must never import them.
  getKey: (id: string) => api.get<KeyData>(`${base(id)}/key`),
  putKeyItems: (id: string, body: { items: KeyAnswer[] } | { pasted: string }) =>
    api.put<SavedKey>(`${base(id)}/key/items`, { ...body, save: nextSave() }),
  /** Sends the answers on screen: the server refuses the review if the stored ones differ. */
  reviewKey: (id: string, items: KeyAnswer[]) => api.post<SavedKey>(`${base(id)}/key/review`, { items, all: nextSave() }),
  /** The same for one answer the teacher picked out. It also stands against one this page sent before. */
  reviewAnswer: (id: string, item: KeyAnswer) => api.post<SavedKey>(`${base(id)}/key/review`, { items: [item], save: nextSave() }),
  /** Published tests only: a new key version, and every finished attempt graded with it. */
  correctKey: (id: string, baseVersion: number, items: { number: number; answers: string[] }[]) =>
    api.post<CorrectionResult>(`${base(id)}/key/corrections`, { baseVersion, items }),
  keyHistory: (id: string) => api.get<KeyHistory>(`${base(id)}/key/history`),
  keySourceUrl: (id: string, revision: string) =>
    api.get<{ url: string; expiresIn: number }>(`${base(id)}/key-source-url?revision=${encodeURIComponent(revision)}`),
  /** Refused, with nothing changed, when no answers can be read from the file. */
  uploadKeySource: (id: string, file: File) => api.upload<KeySourceInfo>(`${base(id)}/key-source?read=true`, file),
  /** `keep`: questions whose typed answer may not be saved yet. */
  importKey: (id: string, keep: string[]) => api.post<ImportCounts>(`${base(id)}/key/import`, { keep }),
  scanKey: (id: string) => api.post<JobState>(`${base(id)}/key/scan`),
};
