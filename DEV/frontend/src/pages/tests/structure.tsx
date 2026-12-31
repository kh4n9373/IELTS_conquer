import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router';
import { PdfViewer, pdfUrlKey } from '../../components/pdf-viewer';
import { Empty, ErrorAlert, Icon, LiveInput, Loading } from '../../components/ui';
import { MAX_ANSWER } from '../../lib/exam-api';
import { useI18n } from '../../lib/i18n';
import { GROUP_OF, nextSave, pageCount, QUESTION_TYPES, testsApi, type KeyItem, type QuestionType, type Section, type StructureSection, type TestDetail, type TypedAt } from '../../lib/tests-api';
import { detailKey, useTest } from './editor';
import { ImportPanel } from './import';
import { markQuestions } from './unsaved';

/** [2, 3, 5] becomes "2-3, 5". */
export function formatPages(pages: number[]): string {
  const out: string[] = [];
  for (let i = 0; i < pages.length; i++) {
    let end = i;
    while (end + 1 < pages.length && pages[end + 1] === pages[end]! + 1) end++;
    out.push(end > i + 1 ? `${pages[i]}-${pages[end]}` : pages.slice(i, end + 1).join(', '));
    i = end;
  }
  return out.join(', ');
}

/** "2-3, 5" becomes [2, 3, 5]. Anything that is not a page number gives null. */
export function parsePages(text: string): number[] | null {
  const pages: number[] = [];
  for (const part of text.split(/[,;\s]+/).filter(Boolean)) {
    const match = /^(\d{1,4})(?:-(\d{1,4}))?$/.exec(part);
    if (!match) return null;
    const first = Number(match[1]);
    const last = Number(match[2] ?? match[1]);
    if (first < 1 || last > 5000 || first > last || pages.length + (last - first + 1) > 50) return null;
    for (let p = first; p <= last; p++) pages.push(p);
  }
  return pages;
}

const LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
const FIXED: Partial<Record<QuestionType, string[]>> = { tfng: ['TRUE', 'FALSE', 'NOT GIVEN'], ynng: ['YES', 'NO', 'NOT GIVEN'] };
/** The kinds teachers use most come first in the type list. */
const ORDER: QuestionType[] = ['sentence_completion', 'multiple_choice', 'multiple_choice_multi', 'summary_completion', ...QUESTION_TYPES.filter((q) => !['sentence_completion', 'multiple_choice', 'multiple_choice_multi', 'summary_completion'].includes(q))];
const isChoice = (type: QuestionType) => GROUP_OF[type] === 'multiple_choice';
const hasOptions = (type: QuestionType) => isChoice(type) || GROUP_OF[type] === 'matching' || type === 'summary_completion';
const letters = (answer: string) => answer.toUpperCase().match(/[A-Z]/g) ?? [];
/** A stored key such as "red" is no letter: reading its letters would show D as picked. */
const choiceAnswer = (type: QuestionType, answer: string) => (type === 'multiple_choice' && !/^[a-z][\s.,;:!?]*$/i.test(answer) ? '' : answer);

/** `answer` is the text in the answer box: "B", "A, C", "TRUE", or variants split by ";". */
/** `group` is the uid of the first question of a "choose two" set, graded together in either order. */
/** `typedAt` is when the teacher last changed the answer here. */
type DraftQ = { uid: number; number: number; type: QuestionType; prompt: string; options: string[]; answer: string; wordLimit: number | null; group?: number | null; typedAt?: TypedAt };
type DraftSection = { uid: number; title: string; body: string; passage: string; pages: string; minutes: number | null; unitsPrimary: string[]; unitsSecondary: string[]; qs: DraftQ[] };

/** The page's own number for a question. Not used again after a reload, which keeps the same page. */
const next = () => nextSave().number;
/** Edits not saved yet, per test, so moving to another step and back keeps them.
 * shortcut: lost on a page reload, move to sessionStorage if that bites. */
const unsaved = new Map<string, DraftSection[]>();
function keepUnsaved(testId: string, list: DraftSection[] | null) {
  if (list) unsaved.set(testId, list);
  else unsaved.delete(testId);
  markQuestions(testId, list !== null);
}
/** What the server last had for each question here, by uid. A save marks as reviewed only what differs from it.
 * `answers` is null from sending a typed answer until the last save is confirmed: a failed save may still have arrived.
 * `typedAt` is of the last answer the server has decided on: the same one is never sent as typed again. */
const stored = new Map<number, { id: string | null; answers: string | null; typed: boolean; typedAt?: TypedAt }>();
/** The number of the last save started for each test. Leaving the step can start one while another is running. */
const lastSave = new Map<string, number>();

/** Answers typed here that the server has not confirmed yet, by question id. */
export function unconfirmedAnswers(testId: string): Map<string, string[]> {
  const typed = (unsaved.get(testId) ?? []).flatMap((s) => s.qs).filter((q) => q.typedAt && q.typedAt !== stored.get(q.uid)?.typedAt);
  return new Map(typed.flatMap((q) => { const id = stored.get(q.uid)?.id; return id ? [[id, keyAnswers(q)] as const] : []; }));
}

/** Points each grouped question at its group's first question by uid, so renumbering keeps the set. */
function withGroups(qs: DraftQ[], groups: (number | null)[]): DraftQ[] {
  const uidOf = new Map(qs.map((q) => [q.number, q.uid]));
  return qs.map((q, i) => ({ ...q, group: uidOf.get(groups[i] ?? -1) ?? null }));
}

const answerText = (type: QuestionType, answers: string[]) => (isChoice(type) ? choiceAnswer(type, answers[0] ?? '') : answers.join('; '));

function fromServer(sections: Section[], items: KeyItem[]): DraftSection[] {
  return sections.map((s) => ({
    uid: next(),
    title: s.title,
    body: s.body,
    passage: formatPages(s.passagePages),
    pages: formatPages(s.questionPages),
    minutes: s.suggestedMinutes,
    unitsPrimary: s.unitsPrimary,
    unitsSecondary: s.unitsSecondary,
    qs: withGroups(s.questions.map((q) => {
      const answers = items.find((i) => i.questionId === q.id)?.answers ?? [];
      const draft: DraftQ = { uid: next(), number: q.number, type: q.questionType, prompt: q.prompt, options: q.options, wordLimit: q.wordLimit, answer: answerText(q.questionType, answers) };
      stored.set(draft.uid, { id: q.id, answers: JSON.stringify(keyAnswers(draft)), typed: false });
      return draft;
    }), s.questions.map((q) => q.answerGroup ?? null)),
  }));
}

function keyAnswers(q: DraftQ): string[] {
  if (isChoice(q.type)) {
    const picked = [...new Set(letters(q.answer))].sort();
    if (picked.length === 0) return [];
    return q.type === 'multiple_choice' ? [picked[0] as string] : [picked.join(', ')];
  }
  return q.answer.split(';').map((a) => a.trim()).filter(Boolean);
}

/** One page for both ways of making a test: what changes is the left pane (PDF or passage text). */
export function StructurePage() {
  const { test } = useTest();
  const readerOff = useReaderOff(test);
  if (test.authoring === 'pdf' && test.status === 'draft') {
    if (!test.studentPdf) return <PdfUpload />;
    // A scan needs a worker with MinerU, which the server does not have: until one takes it, nobody is reading it.
    if (isWaiting(test) && !test.studentPdf.hasTextLayer) return <ReaderOff scan />;
    if (test.ocr && ['queued', 'running'].includes(test.ocr.state)) return readerOff ? <ReaderOff /> : <Processing />;
  }
  if (test.authoring === 'manual' && test.status === 'draft') return <ManualDraft />;
  return <QuestionsLoader />;
}

/** Questions imported from AI are added on the server, so the editor reopens on the stored test. */
function ManualDraft() {
  const [round, setRound] = useState({ n: 0, tab: 0 });
  return <QuestionsLoader key={round.n} tab={round.tab} onReload={(tab) => setRound((r) => ({ n: r.n + 1, tab }))} />;
}

function ImportDialog({ testId, beforeImport, onDone, onClose }: {
  testId: string;
  beforeImport: () => Promise<boolean>;
  onDone: (test: TestDetail) => void;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (el && !el.open) el.showModal();
  }, []);
  return (
    <dialog ref={ref} className="import-dialog" aria-labelledby="import-title" onCancel={(e) => { e.preventDefault(); onClose(); }}>
      <div className="import-dialog-head">
        <h2 id="import-title">{t.tests.importAi.title}</h2>
        <button type="button" className="ghost" aria-label={t.tests.importAi.close} onClick={onClose}>×</button>
      </div>
      <ImportPanel testId={testId} beforeImport={beforeImport} onDone={onDone} />
    </dialog>
  );
}

function PdfUpload({ compact = false }: { compact?: boolean }) {
  const { t } = useI18n();
  const p = t.tests.pdfFlow;
  const { test } = useTest();
  const client = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const send = useMutation({
    mutationFn: (chosen: File) => testsApi.uploadPdf(test.id, chosen, true),
    onSuccess: () => {
      setFile(null);
      client.invalidateQueries({ queryKey: detailKey(test.id) });
      client.invalidateQueries({ queryKey: pdfUrlKey(test.id) });
      client.invalidateQueries({ queryKey: ['tests'] });
    },
  });
  if (compact)
    return (
      <label className="button-link auto file-button">
        <span>{send.isPending ? p.uploading : p.replace}</span>
        <input type="file" accept="application/pdf" disabled={send.isPending} onChange={(e) => { const f = e.target.files?.[0]; if (f) send.mutate(f); e.target.value = ''; }} />
      </label>
    );
  return (
    <section className="panel pdf-upload">
      <h2>{p.title}</h2>
      <div className={`drop${send.isError ? ' is-bad' : ''}`}>
        <strong>{file ? file.name : t.tests.form.pdfNone}</strong>
        <input aria-label={t.tests.form.pdf} type="file" accept="application/pdf" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      </div>
      <p className="muted">{p.consent}</p>
      <ErrorAlert error={send.error} />
      {send.isError && <p className="muted">{t.tests.form.uploadHelp}</p>}
      <button className="primary-wide" disabled={!file || send.isPending} onClick={() => file && send.mutate(file)}>
        <span>{send.isPending ? p.uploading : p.send}</span>
        <Icon name="arrow" />
      </button>
    </section>
  );
}

/** The longest one file may hold the worker (`LEASE` in the backend's `ocr_jobs.py`). Behind one file, a normal wait ends sooner. */
const READER_OFF_MS = 15 * 60_000;

/** No worker ever took the file: a failed try leaves an `errorCode`. */
const isWaiting = (test: TestDetail) => test.ocr?.state === 'queued' && test.ocr.errorCode === null;

/** True once the file has waited `READER_OFF_MS`.
 * shortcut: the API gives no waiting time, so this browser keeps when it first saw the file wait. Another browser
 * counts from its own first look: return the job's `created_at` if that bites. */
function useReaderOff(test: TestDetail): boolean {
  const waiting = isWaiting(test);
  const [off, setOff] = useState(false);
  useEffect(() => {
    const key = `panxg-pdf-waits-since:${test.id}`;
    setOff(false);
    let since = Date.now();
    try {
      if (!waiting) return localStorage.removeItem(key);
      since = Number(localStorage.getItem(key)) || since;
      localStorage.setItem(key, String(since));
    } catch { /* Storage can be blocked: the wait then counts from opening this page. */ }
    if (!waiting) return;
    const timer = setTimeout(() => setOff(true), since + READER_OFF_MS - Date.now());
    return () => clearTimeout(timer);
  }, [waiting, test.id]);
  return waiting && off;
}

function ReaderOff({ scan = false }: { scan?: boolean }) {
  const p = useI18n().t.tests.pdfFlow;
  return (
    <section className="panel processing" role="status">
      <span className="tag">{p.waiting}</span>
      <h2>{scan ? p.scanTitle : p.readerOffTitle}</h2>
      <p className="muted">{scan ? p.scanBody : p.readerOffBody}</p>
      <p className="muted">{scan ? p.scanNow : p.readerOffNow}</p>
      <Link className="button-link" to="/tests/new?authoring=manual" viewTransition>
        <span>{p.writeOwn}</span>
        <Icon name="arrow" />
      </Link>
    </section>
  );
}

function Processing() {
  const { t } = useI18n();
  return (
    <section className="panel processing" role="status">
      <span className="tag">{t.tests.pdfFlow.processing}</span>
      <h2>{t.tests.pdfFlow.processingTitle}</h2>
      <p className="muted">{t.tests.pdfFlow.processingBody}</p>
      <Loading />
    </section>
  );
}

/** Loads the current answers once, so every question opens with its answer beside it. */
function QuestionsLoader({ tab = 0, onReload }: { tab?: number; onReload?: (tab: number) => void }) {
  const { test } = useTest();
  const key = useQuery({ queryKey: ['test', test.id, 'key'], queryFn: () => testsApi.getKey(test.id) });
  // Coming back from another step waits for fresh answers, so the editor never opens on stale ones.
  if (key.isPending || (key.isFetching && !key.isFetchedAfterMount)) return <Loading />;
  if (key.isError) return <ErrorAlert error={key.error} />;
  return <QuestionsEditor sections={test.sections} items={key.data.items} revision={key.data.keyRevision} tab={tab} onReload={onReload} />;
}

function QuestionsEditor({ sections, items, revision, tab, onReload }: { sections: Section[]; items: KeyItem[]; revision: number; tab: number; onReload?: (tab: number) => void }) {
  const { t } = useI18n();
  const m = t.tests.manual;
  const { test } = useTest();
  const pdf = test.authoring === 'pdf';
  const client = useQueryClient();
  const navigate = useNavigate();
  const locked = test.status !== 'draft';
  const [drafts, setDrafts] = useState<DraftSection[]>(() => unsaved.get(test.id) ?? fromServer(sections, items));
  const [open, setOpen] = useState(tab);
  const [importing, setImporting] = useState(false);
  const [dirty, setDirty] = useState(() => unsaved.has(test.id));
  const [badPages, setBadPages] = useState(false);
  const [pdfPage, setPdfPage] = useState(() => sections[0]?.passagePages[0] ?? 1);
  const ocrFailed = pdf && test.ocr?.state === 'failed';

  const build = (list: DraftSection[]): StructureSection[] | null => {
    let counter = 0;
    const out: StructureSection[] = [];
    for (const d of list) {
      const passagePages = parsePages(d.passage);
      const questionPages = parsePages(d.pages);
      if (passagePages === null || questionPages === null) return null;
      // A PDF keeps its own numbering; a typed test is numbered in order.
      const numbered = d.qs.map((q) => ({ q, number: pdf ? q.number : ++counter }));
      const numOf = new Map(numbered.map(({ q, number }) => [q.uid, number]));
      out.push({
        title: d.title.trim() || m.section(out.length + 1),
        body: d.body,
        suggestedMinutes: d.minutes,
        passagePages,
        questionPages,
        unitsPrimary: d.unitsPrimary,
        unitsSecondary: d.unitsSecondary,
        ranges: [],
        questions: numbered.map(({ q, number }) => {
          const lead = q.group != null && q.type === 'multiple_choice' ? numOf.get(q.group) : undefined;
          const answers = keyAnswers(q);
          const was = stored.get(q.uid);
          return {
            id: was?.id ?? null,
            uid: q.uid,
            typedAt: q.typedAt,
            number,
            questionType: q.type,
            prompt: q.prompt.trim(),
            // Kept even for types without an option box here: an imported note or table can have a word bank.
            options: q.options.map((o) => o.trim()).filter(Boolean),
            ...(GROUP_OF[q.type] === 'completion' && q.wordLimit ? { wordLimit: q.wordLimit } : {}),
            ...(lead !== undefined ? { answerGroup: lead } : {}),
            answers,
            answerFrom: q.typedAt && q.typedAt !== was?.typedAt && was?.answers !== JSON.stringify(answers) ? 'typing' : was?.typed ? 'typed' : 'stored',
          };
        }),
      });
    }
    return out;
  };

  const latest = useRef(drafts);
  latest.current = drafts;
  const save = useMutation({
    mutationFn: async (list: DraftSection[]) => {
      const built = build(list);
      setBadPages(built === null);
      if (built === null) throw new Error(m.badPages);
      const sent = built.flatMap((s) => s.questions ?? []);
      const questions = list.flatMap((d) => d.qs);
      questions.forEach((q, i) => {
        if (sent[i]!.answerFrom === 'typing') stored.set(q.uid, { id: sent[i]!.id, answers: null, typed: true, typedAt: stored.get(q.uid)?.typedAt });
      });
      const seq = nextSave();
      lastSave.set(test.id, seq.number);
      const saved = await testsApi.putStructure(test.id, built, seq);
      const ids = new Map(saved.sections.flatMap((s) => s.questions).map((q) => [q.number, q.id]));
      // The key holds a newer answer than the one sent, for example one typed in step 3: show that one.
      const kept = new Map<number, { sent: DraftQ; answer: string }>();
      // An older save says nothing about what a newer one left on the server.
      if (lastSave.get(test.id) === seq.number) questions.forEach((q, i) => {
        const { number, answers, answerFrom } = sent[i]!;
        const newer = saved.keptAnswers?.find((k) => k.number === number);
        const shown = newer ? { ...q, answer: answerText(q.type, newer.answers) } : q;
        if (newer) kept.set(q.uid, { sent: q, answer: shown.answer });
        stored.set(q.uid, { id: ids.get(number)!, answers: JSON.stringify(newer ? keyAnswers(shown) : answers), typed: answerFrom !== 'stored' && !newer, typedAt: q.typedAt });
      });
      client.setQueryData(detailKey(test.id), (old: typeof test | undefined) => (old ? { ...old, sections: saved.sections } : old));
      client.invalidateQueries({ queryKey: ['test', test.id] });
      if (unsaved.get(test.id) === list) keepUnsaved(test.id, null);
      if (latest.current === list) setDirty(false);
      // An answer changed since this save was sent stays.
      if (kept.size > 0) setDrafts((now) => now.map((d) => ({ ...d, qs: d.qs.map((q) => {
        const newer = kept.get(q.uid);
        return newer && q.typedAt === newer.sent.typedAt ? { ...q, answer: newer.answer, typedAt: undefined } : q;
      }) })));
    },
  });

  // Every edit is saved a moment after typing stops; a failed save waits for the next edit.
  useEffect(() => {
    if (!dirty || locked) return;
    keepUnsaved(test.id, drafts);
    if (save.isPending || (save.isError && save.variables === drafts)) return;
    const timer = setTimeout(() => save.mutate(drafts), 800);
    return () => clearTimeout(timer);
  }, [drafts, dirty, locked, save, test.id]);
  // Leaving the step saves what the timer has not saved yet.
  const flush = useRef(() => {});
  flush.current = () => {
    if (dirty && !locked && save.variables !== drafts) save.mutate(drafts);
  };
  useEffect(() => () => flush.current(), []);

  const edit = (change: (list: DraftSection[]) => DraftSection[]) => {
    setDrafts(change);
    setDirty(true);
  };
  const current = drafts[Math.min(open, drafts.length - 1)];
  const patchSection = (change: Partial<DraftSection>) => current && edit((list) => list.map((x) => (x.uid === current.uid ? { ...x, ...change } : x)));
  const patchQ = (q: number, edited: Partial<DraftQ>) => {
    const change = 'answer' in edited ? { ...edited, typedAt: { number: pageCount(), revision } } : edited;
    if (current) edit((list) => list.map((x) => (x.uid === current.uid ? { ...x, qs: x.qs.map((y) => (y.uid === q ? { ...y, ...change } : y)) } : x)));
  };
  const addSection = () => {
    edit((list) => [...list, { uid: next(), title: m.section(list.length + 1), body: '', passage: '', pages: '', minutes: null, unitsPrimary: [], unitsSecondary: [], qs: [] }]);
    setOpen(drafts.length);
  };
  const addQuestion = () => {
    if (!current) return;
    // A new question starts like the one above it, so a word bank or option set is not typed twice.
    const last = current.qs.at(-1);
    const type = last?.type ?? 'multiple_choice';
    const top = Math.max(0, ...drafts.flatMap((d) => d.qs.map((q) => q.number)));
    const options = last && hasOptions(type) ? last.options : hasOptions(type) ? ['', '', '', ''] : [];
    patchSection({ qs: [...current.qs, { uid: next(), number: top + 1, type, prompt: '', options, answer: '', wordLimit: last?.wordLimit ?? null, typedAt: { number: pageCount(), revision } }] });
  };
  const pick = (index: number) => {
    setOpen(index);
    const first = parsePages(drafts[index]?.passage ?? '')?.[0];
    if (first) setPdfPage(first);
  };
  const goOn = async () => {
    if (dirty && !locked && !(await save.mutateAsync(drafts).then(() => true, () => false))) return;
    navigate(`/tests/${test.id}/key`);
  };
  // Pending edits are saved first, so the append lands after what is on screen.
  const beforeImport = async () => !dirty || (await save.mutateAsync(drafts).then(() => true, () => false));
  const imported = (fresh: TestDetail) => {
    keepUnsaved(test.id, null);
    client.setQueryData(detailKey(test.id), fresh);
    void client.invalidateQueries({ queryKey: ['test', test.id, 'key'] });
    onReload?.(drafts.length);
  };
  const total = drafts.reduce((n, d) => n + d.qs.length, 0);
  let shown = drafts.slice(0, open).reduce((n, d) => n + d.qs.length, 0);

  return (
    <div className="qe">
      <div className="qe-left">
        {pdf ? (
          <PdfViewer testId={test.id} hasPdf={test.studentPdf !== null} page={pdfPage} onPageChange={setPdfPage} />
        ) : current ? (
          <section className="panel" aria-label={m.content}>
            <fieldset className="stack" disabled={locked}>
              <label className="plain">{m.sectionTitle}
                <input type="text" value={current.title} maxLength={120} onChange={(e) => patchSection({ title: e.target.value })} />
              </label>
              <label className="plain">{m.body}
                <textarea rows={16} value={current.body} maxLength={50000} placeholder={m.bodyHint} onChange={(e) => patchSection({ body: e.target.value })} />
              </label>
            </fieldset>
          </section>
        ) : (
          <Empty title={m.area}>{m.empty}</Empty>
        )}
      </div>
      <section className="panel qe-right" aria-label={m.area}>
        {ocrFailed && (
          <div className="alert" role="alert">
            <span>{test.ocr?.errorCode === 'scan_too_long' ? t.tests.pdfFlow.tooLong : t.tests.pdfFlow.failed}</span>
            {!locked && <button type="button" className="secondary" onClick={() => void testsApi.retryOcr(test.id).then(() => client.invalidateQueries({ queryKey: detailKey(test.id) }))}>{t.tests.pdfFlow.retry}</button>}
          </div>
        )}
        <div className="qe-tabs" role="tablist" aria-label={m.area}>
          {drafts.map((d, i) => (
            <button key={d.uid} type="button" role="tab" aria-selected={i === open} className={`xb${i === open ? ' is-on' : ''}`} onClick={() => pick(i)}>{d.title || m.section(i + 1)}</button>
          ))}
          {!locked && <button type="button" className="secondary" onClick={addSection}><Icon name="plus" /><span>{m.addSection}</span></button>}
          {pdf && !locked && <PdfUpload compact />}
          {!pdf && !locked && onReload && (
            <button type="button" className="secondary qe-import" onClick={() => setImporting(true)}><Icon name="plus" /><span>{t.tests.importAi.title}</span></button>
          )}
        </div>
        {importing && <ImportDialog testId={test.id} beforeImport={beforeImport} onDone={imported} onClose={() => setImporting(false)} />}
        {current && (
          <fieldset className="stack" disabled={locked}>
            <div className="qe-head">
              {pdf && (
                <>
                  <label className="plain">{m.sectionTitle}
                    <input type="text" value={current.title} maxLength={120} onChange={(e) => patchSection({ title: e.target.value })} />
                  </label>
                  <label className="plain">{t.tests.structure.passagePages}
                    <input type="text" value={current.passage} placeholder={t.tests.structure.pagesHint} onChange={(e) => patchSection({ passage: e.target.value })} />
                  </label>
                  <label className="plain">{t.tests.structure.questionPages}
                    <input type="text" value={current.pages} placeholder={t.tests.structure.pagesHint} onChange={(e) => patchSection({ pages: e.target.value })} />
                  </label>
                </>
              )}
            </div>
            {current.qs.map((q) => {
              const n = pdf ? q.number : ++shown;
              const picked = new Set(letters(q.answer));
              const fixed = FIXED[q.type];
              const bank = q.type === 'summary_completion' ? q.options.map((o) => o.trim()).filter(Boolean) : [];
              const optionLabel = q.type === 'summary_completion' ? m.bank : m.options;
              const toggle = (letter: string) => {
                if (q.type === 'multiple_choice') return patchQ(q.uid, { answer: letter });
                // A letter that is no option has no button to take it out again.
                const set = new Set([...picked].filter((l) => LETTERS.indexOf(l) < q.options.length));
                if (set.has(letter)) set.delete(letter);
                else set.add(letter);
                patchQ(q.uid, { answer: [...set].sort().join(', ') });
              };
              return (
                <div key={q.uid} className="qrow" role="group" aria-label={m.question(n)}>
                  <div className="mq-head">
                    <strong>{m.question(n)}</strong>
                    <select aria-label={m.kind} value={q.type} onChange={(e) => {
                      const type = e.target.value as QuestionType;
                      patchQ(q.uid, { type, answer: '', options: hasOptions(type) ? (q.options.length ? q.options : ['', '', '', '']) : [] });
                    }}>
                      {ORDER.map((k) => <option key={k} value={k}>{t.tests.questionTypes[k]}</option>)}
                    </select>
                    {!locked && <button type="button" className="danger ghost" onClick={() => patchSection({ qs: current.qs.filter((x) => x.uid !== q.uid) })}>{m.removeQuestion}</button>}
                  </div>
                  <label className="plain">{m.prompt}
                    <textarea rows={2} value={q.prompt} maxLength={2000} placeholder={GROUP_OF[q.type] === 'completion' ? m.promptHint : undefined} onChange={(e) => patchQ(q.uid, { prompt: e.target.value })} />
                  </label>
                  {hasOptions(q.type) && (
                    <div className="mq-options" role="group" aria-label={optionLabel}>
                      <span className="mq-label">{optionLabel}{isChoice(q.type) && <span className="muted"> · {m.pickHint}</span>}</span>
                      {q.options.map((o, i) => {
                        const letter = LETTERS[i] as string;
                        return (
                          <div key={i} className="mq-option">
                            {isChoice(q.type) ? (
                              <button type="button" className={`xb mq-pick${picked.has(letter) ? ' is-on' : ''}`} aria-pressed={picked.has(letter)} aria-label={m.correct(letter)} onClick={() => toggle(letter)}>{letter}</button>
                            ) : (
                              <span className="mq-letter">{q.type === 'summary_completion' ? i + 1 : letter}</span>
                            )}
                            <input type="text" value={o} maxLength={MAX_ANSWER} aria-label={`${optionLabel} ${q.type === 'summary_completion' ? i + 1 : letter}`}
                              onChange={(e) => patchQ(q.uid, { options: q.options.map((x, j) => (j === i ? e.target.value : x)) })} />
                            {!locked && <button type="button" className="ghost mq-remove" aria-label={m.removeOption} onClick={() => patchQ(q.uid, { options: q.options.filter((_, j) => j !== i), ...(isChoice(q.type) ? { answer: '' } : {}) })}>×</button>}
                          </div>
                        );
                      })}
                      {!locked && q.options.length < 26 && <button type="button" className="secondary" onClick={() => patchQ(q.uid, { options: [...q.options, ''] })}><Icon name="plus" /><span>{m.addOption}</span></button>}
                    </div>
                  )}
                  {!isChoice(q.type) && (
                    <div className="mq-answer">
                      <label className="plain">{m.answer}
                        {fixed || bank.length > 0 ? (
                          <select aria-label={m.answerOf(n)} value={q.answer} onChange={(e) => patchQ(q.uid, { answer: e.target.value })}>
                            <option value="">—</option>
                            {(fixed ?? bank).map((o) => <option key={o} value={o}>{o}</option>)}
                            {/* A key such as "A" for "A fish", or a misread one, is shown as it is stored. */}
                            {q.answer && !(fixed ?? bank).includes(q.answer) && <option value={q.answer}>{q.answer}</option>}
                          </select>
                        ) : (
                          <LiveInput aria-label={m.answerOf(n)} value={q.answer} placeholder={m.answerHint} onEdit={(answer) => patchQ(q.uid, { answer })} />
                        )}
                      </label>
                      {GROUP_OF[q.type] === 'completion' && (
                        <label className="plain small">{t.tests.structure.wordLimit}
                          <input type="number" min={1} max={20} value={q.wordLimit ?? ''} onChange={(e) => patchQ(q.uid, { wordLimit: e.target.value ? Math.min(20, Math.max(1, Number(e.target.value))) : null })} />
                        </label>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
            {!locked && (
              <div className="row-actions">
                <button type="button" className="secondary" onClick={addQuestion}><Icon name="plus" /><span>{m.addQuestion}</span></button>
                <button type="button" className="danger ghost" onClick={() => { edit((list) => list.filter((x) => x.uid !== current.uid)); setOpen(0); }}>{m.removeSection}</button>
              </div>
            )}
          </fieldset>
        )}
        {drafts.length === 0 && <Empty title={m.area}>{pdf ? m.emptyPdf : m.empty}</Empty>}
        <p className="total"><strong>{m.total(drafts.length, total)}</strong></p>
        {badPages && <p className="alert" role="alert"><span>{m.badPages}</span></p>}
        {!badPages && <ErrorAlert error={save.error} />}
        {!locked && dirty && !save.isError && <p className="muted" role="status">{m.saving}</p>}
        {locked && <p className="muted">{t.tests.locked}</p>}
        <div className="row-actions end">
          <button type="button" disabled={save.isPending} onClick={() => void goOn()}><span>{t.tests.next}</span><Icon name="arrow" /></button>
        </div>
      </section>
    </div>
  );
}
