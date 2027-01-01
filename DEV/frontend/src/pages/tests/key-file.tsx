import { skipToken, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type ReactNode } from 'react';
import { ErrorAlert } from '../../components/ui';
import { ApiError } from '../../lib/api';
import { useI18n } from '../../lib/i18n';
import { testsApi, type KeyItem, type KeyNote, type SectionQuestion } from '../../lib/tests-api';

const TYPES = {
  pdf: 'application/pdf',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
};
const ACCEPT = `.pdf,.docx,${TYPES.pdf},${TYPES.docx}`;
const LETTERS = ['multiple_choice', 'matching_features', 'matching_information', 'sentence_endings'];

/** What the last file gave. Notes are by question id: a number can move to another question. */
type Result = { name: string; filled: number; unmatched: number[]; notes: Map<string, KeyNote> };

/** By its name: a computer without Word gives a .docx no type. */
const extension = (file: File) => file.name.toLowerCase().split('.').at(-1) ?? '';
const isImage = (file: File) => file.type.startsWith('image/') || ['png', 'jpg', 'jpeg', 'heic', 'webp'].includes(extension(file));

/** The answer key read from a file, for the draft key page.
 * `typed`: questions whose typed answer may not be saved yet, which the file must leave alone. */
export function useKeyFile(testId: string, keyQuery: readonly unknown[], typed: () => string[], onDone: () => void) {
  const client = useQueryClient();
  const resultKey = ['test', testId, 'key-file'] as const;
  // In the cache, so the reasons are still there when the teacher comes back from another step.
  const result = useQuery<Result>({ queryKey: resultKey, queryFn: skipToken, gcTime: Infinity, staleTime: Infinity }).data;
  const [file, setFile] = useState<File | null>(null);
  const read = useMutation({
    mutationFn: async (chosen: File) => {
      const type = TYPES[extension(chosen) as keyof typeof TYPES];
      await testsApi.uploadKeySource(testId, new File([chosen], chosen.name, { type }));
      const found = await testsApi.importKey(testId, typed());
      const key = await client.fetchQuery({ queryKey: keyQuery, queryFn: () => testsApi.getKey(testId) });
      const ids = new Map(key.items.map((i) => [i.number, i.questionId]));
      const notes = new Map(found.notes.flatMap((n) => { const id = ids.get(n.number); return id ? [[id, n] as const] : []; }));
      client.setQueryData<Result>(resultKey, { name: chosen.name, filled: found.filled, unmatched: found.unmatchedNumbers, notes });
    },
    onSuccess: () => setFile(null),
    onSettled: onDone,
  });
  const choose = (chosen: File) => {
    read.reset();
    client.removeQueries({ queryKey: resultKey });
    setFile(chosen);
  };
  return { file, result: file ? undefined : result, choose, read };
}
type KeyFile = ReturnType<typeof useKeyFile>;

export function PickKeyFile({ from, children }: { from: KeyFile; children: ReactNode }) {
  return (
    <label className="button-link auto secondary file-button">
      <span>{children}</span>
      <input type="file" accept={ACCEPT} onChange={(e) => { const f = e.target.files?.[0]; if (f) from.choose(f); e.target.value = ''; }} />
    </label>
  );
}

/** The chosen file, what is wrong with it, or what it gave. `flagged` and `missing` are the rows as they are now. */
export function KeyFilePanel({ from, flagged, missing }: { from: KeyFile; flagged: number[]; missing: number[] }) {
  const { t } = useI18n();
  const c = t.tests.key.file;
  const { file, result, read } = from;
  const other = <PickKeyFile from={from}>{c.other}</PickKeyFile>;

  if (result)
    return (
      <>
        <div className="key-file">
          <div><strong>{result.name}</strong><span className="muted">{c.done}</span></div>
          <div className="row-actions">{other}</div>
        </div>
        <div className="key-sum" role="status">
          <div><b>{result.filled}</b><span>{c.filled}</span></div>
          <div className={flagged.length > 0 ? 'is-look' : undefined}><b>{flagged.length}</b><span>{c.look}</span>{flagged.length > 0 && <small>{c.questions(flagged)}</small>}</div>
          <div><b>{missing.length}</b><span>{c.missing}</span>{missing.length > 0 && <small>{c.questions(missing)}</small>}</div>
          <div><b>{result.unmatched.length}</b><span>{c.unmatched}</span>{result.unmatched.length > 0 && <small>{c.numbers(result.unmatched)}</small>}</div>
        </div>
      </>
    );
  if (!file) return null;

  const code = read.error instanceof ApiError ? read.error.code : '';
  const kind = extension(file);
  const problem = isImage(file) ? c.image
    : kind === 'doc' ? c.doc
    : !(kind in TYPES) ? c.otherKind
    : code === 'key_no_text_layer' ? c.scan
    : code === 'key_no_answers' ? c.none
    : ['corrupt_pdf', 'encrypted_pdf', 'too_many_pages', 'corrupt_docx', 'docx_too_large', 'file_too_large', 'not_pdf'].includes(code)
      ? { title: c.unreadable, body: [t.errors[code] ?? '', c.typeInstead] }
      : null;
  if (problem)
    return (
      <div className="key-file is-bad" role="alert">
        <div><strong>{problem.title(file.name)}</strong>{problem.body.map((line) => <p key={line}>{line}</p>)}</div>
        <div className="row-actions">{other}</div>
      </div>
    );
  return (
    <>
      <div className="key-file">
        <div><strong>{file.name}</strong><span className="muted" role="status">{read.isPending ? c.reading : c.note}</span></div>
        {read.isPending
          ? <div className="key-file-bar" role="progressbar" aria-label={c.progress}><i /></div>
          : <div className="row-actions">{other}<button type="button" autoFocus onClick={() => read.mutate(file)}>{c.read}</button></div>}
      </div>
      <ErrorAlert error={read.error} />
    </>
  );
}

/** Why a row needs a look after reading a file, or that the teacher's own answer was kept. */
export function KeyFileNote({ note, question, item }: { note: KeyNote | undefined; question: SectionQuestion; item: KeyItem | undefined }) {
  const { t } = useI18n();
  const c = t.tests.key.file;
  if (!note || !item) return null;
  if (note.reason === 'kept') return item.origin === 'manual' && !item.reviewed && !item.flagged ? <span className="key-kept">{c.kept}</span> : null;
  if (!item.flagged) return null;
  const now = item.answers.join('; ');
  // An answer changed since then is not the one the note is about.
  if (note.reason === 'conflict')
    return item.reviewed ? <span className="key-note">{note.file.length > 0 ? c.conflict(note.file.join('; '), now) : c.conflictBlank(now)}</span> : null;
  if (item.origin !== 'text_layer') return null;
  const kind = question.questionType;
  const text = note.reason === 'blank' ? c.blank
    : note.reason === 'unsure' ? c.unsure
    : note.reason === 'too_long' ? c.tooLong(Math.max(...item.answers.map((a) => a.split(/\s+/).length)), question.wordLimit ?? 0)
    : kind === 'tfng' ? c.onlyTfng
    : kind === 'ynng' ? c.onlyYnng
    : kind === 'matching_headings' ? c.onlyRoman
    : LETTERS.includes(kind) ? c.onlyLetter
    : c.notOption;
  return <span className="key-note">{text}</span>;
}
