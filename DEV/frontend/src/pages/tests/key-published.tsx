import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { Empty, ErrorAlert, Icon, Loading, Notice } from '../../components/ui';
import { ApiError } from '../../lib/api';
import { MAX_ANSWER } from '../../lib/exam-api';
import { useI18n } from '../../lib/i18n';
import { errorText } from '../../lib/messages';
import { testsApi, type Correction, type CorrectionResult, type KeyData, type SectionQuestion } from '../../lib/tests-api';
import { useDateTime } from '../assignments/list';
import { useTest } from './editor';

const MAX_ANSWERS = 20;

/** One text box holds every accepted answer. Repeats are dropped, as on the server. */
const parse = (text: string) => {
  const seen = new Set<string>();
  return text.split(';').map((a) => a.trim()).filter((a) => {
    const k = a.toLowerCase();
    return a !== '' && !seen.has(k) && seen.add(k);
  });
};

type Change = { number: number; before: string; answers: string[] };

/** The key of a published test: read it, correct it, and see what past corrections changed. */
export function PublishedKey() {
  const { t, formatDate } = useI18n();
  const { test } = useTest();
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const showHistory = params.get('view') === 'history';
  const key = useQuery({ queryKey: ['test', test.id, 'key'], queryFn: () => testsApi.getKey(test.id) });
  const history = useQuery({ queryKey: ['test', test.id, 'key', 'history'], queryFn: () => testsApi.keyHistory(test.id) });
  // The key as it was when editing began. The server refuses the save if a newer version exists by then.
  const [base, setBase] = useState<KeyData | null>(null);
  const [drafts, setDrafts] = useState<Record<number, string>>({});
  const [asking, setAsking] = useState(false);
  const [done, setDone] = useState<CorrectionResult | null>(null);

  const questions = test.sections.flatMap((s) => s.questions).sort((a, b) => a.number - b.number);
  const stop = () => {
    setBase(null);
    setDrafts({});
    setAsking(false);
    save.reset();
  };
  const save = useMutation({
    mutationFn: (changes: Change[]) =>
      testsApi.correctKey(test.id, base?.version ?? 0, changes.map(({ number, answers }) => ({ number, answers }))),
    onSuccess: async (result) => {
      // Scores, statistics and the key itself may all have changed.
      await client.invalidateQueries();
      stop();
      setDone(result);
      if (result.regraded > 0) setParams({ view: 'history' }, { replace: true });
    },
  });

  // Only a first load can fail the page: a failed refetch must not take the edit screen away.
  if (!key.data || !history.data) return key.error || history.error ? <ErrorAlert error={key.error ?? history.error} /> : <Loading />;

  if (base) {
    const stored = answersOf(base);
    const changes: Change[] = [];
    const problems = new Map<number, string>();
    for (const [n, text] of Object.entries(drafts)) {
      const number = Number(n);
      const answers = parse(text);
      const before = stored.get(number) ?? '';
      if (answers.join('; ') === before) continue;
      changes.push({ number, before, answers });
      if (answers.length === 0) problems.set(number, t.tests.correct.empty);
      else if (answers.length > MAX_ANSWERS) problems.set(number, t.tests.correct.tooMany(MAX_ANSWERS));
      else if (answers.some((a) => a.length > MAX_ANSWER)) problems.set(number, t.tests.correct.tooLong(MAX_ANSWER));
    }
    return (
      <>
        <EditTable
          questions={questions}
          stored={stored}
          drafts={drafts}
          changed={changes.map((c) => c.number)}
          problems={problems}
          onDraft={(n, text) => setDrafts((d) => ({ ...d, [n]: text }))}
          onUndo={(n) => setDrafts(({ [n]: _gone, ...rest }) => rest)}
          onCancel={stop}
          onSave={() => {
            void history.refetch(); // the dialog says how many attempts are graded again
            setAsking(true);
          }}
        />
        {asking && (
          <SaveDialog
            changes={changes}
            submitted={history.data.submittedAttempts}
            pending={save.isPending}
            error={key.error ?? save.error}
            onSave={() => save.mutate(changes)}
            onBack={() => {
              save.reset();
              setAsking(false);
            }}
            onDiscard={() => {
              stop();
              void client.invalidateQueries({ queryKey: ['test', test.id, 'key'] });
            }}
            onReload={async () => {
              const fresh = await key.refetch();
              if (!fresh.data) return;
              setBase(fresh.data);
              save.reset();
              setAsking(false);
            }}
          />
        )}
      </>
    );
  }

  return (
    <section className="panel kc-panel" aria-label={showHistory ? t.tests.correct.historyArea : t.tests.key.area}>
      <nav className="kc-tabs" aria-label={t.tests.correct.tabs}>
        <Link to="?" replace preventScrollReset aria-current={showHistory ? undefined : 'page'}>{t.tests.correct.current}</Link>
        <Link to="?view=history" replace preventScrollReset aria-current={showHistory ? 'page' : undefined}>
          {t.tests.correct.history}<span className="kc-count">{history.data.corrections.length}</span>
        </Link>
      </nav>
      {done && <Notice>{done.regraded > 0 ? t.tests.correct.done(done.regraded, done.scoreChanged) : t.tests.correct.doneNone}</Notice>}
      {showHistory ? (
        <History corrections={history.data.corrections} justSaved={done?.version} />
      ) : (
        <>
          <div className="kc-head">
            <div>
              <strong className="big">{t.tests.correct.counts(questions.length, history.data.submittedAttempts)}</strong>
              {key.data.approvedAt && <span className="muted">{t.tests.correct.version(key.data.version ?? 1, formatDate(key.data.approvedAt))}</span>}
            </div>
            <button type="button" className="kc-go" onClick={() => { setDone(null); setBase(key.data); }}>
              <Icon name="pencil" />
              <span>{t.tests.correct.start}</span>
            </button>
          </div>
          <LockNote />
          <ReadTable questions={questions} data={key.data} />
        </>
      )}
    </section>
  );
}

const answersOf = (key: KeyData) => new Map(key.items.map((i) => [i.number, i.answers.join('; ')]));

function LockNote() {
  const { t } = useI18n();
  return (
    <p className="kc-lock">
      <Icon name="lock" />
      <span><strong>{t.tests.correct.lockTitle}</strong> {t.tests.correct.lockBody}</span>
    </p>
  );
}

function ReadTable({ questions, data }: { questions: SectionQuestion[]; data: KeyData }) {
  const { t } = useI18n();
  const items = new Map(data.items.map((i) => [i.number, i]));
  return (
    // Focusable, so a keyboard can scroll it on a narrow screen: nothing inside takes focus.
    <div className="table-scroll" tabIndex={0} role="region" aria-label={t.tests.key.area}>
      <table className="key-table">
        <thead>
          <tr>
            <th scope="col">{t.tests.key.no}</th>
            <th scope="col">{t.tests.key.type}</th>
            <th scope="col">{t.tests.key.answer}</th>
            <th scope="col">{t.tests.key.source}</th>
          </tr>
        </thead>
        <tbody>
          {questions.map((q) => {
            const item = items.get(q.number);
            return (
              <tr key={q.number}>
                <th scope="row">{q.number}</th>
                <td className="muted">{t.tests.questionTypes[q.questionType]}</td>
                <td className="kc-ans">{item?.answers.join('; ')}</td>
                <td className="muted">{item && `${t.tests.key.origin[item.origin]}${item.sourcePage ? `, ${t.tests.key.page(item.sourcePage)}` : ''}`}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function EditTable({ questions, stored, drafts, changed, problems, onDraft, onUndo, onCancel, onSave }: {
  questions: SectionQuestion[];
  stored: Map<number, string>;
  drafts: Record<number, string>;
  changed: number[];
  problems: Map<number, string>;
  onDraft: (number: number, text: string) => void;
  onUndo: (number: number) => void;
  onCancel: () => void;
  onSave: () => void;
}) {
  const { t } = useI18n();
  const bad = [...problems.keys()];
  const summary = bad.length > 0 ? t.tests.correct.toFix(bad) : changed.length > 0 ? t.tests.correct.changed(changed) : t.tests.correct.noChange;
  return (
    <section className="panel kc-panel" aria-label={t.tests.correct.start}>
      <div className="kc-head">
        <div>
          <strong className="big">{t.tests.correct.editing}</strong>
          <span className="muted">{t.tests.correct.hint}</span>
        </div>
      </div>
      <LockNote />
      <div className="table-scroll">
        <table className="key-table">
          <thead>
            <tr>
              <th scope="col">{t.tests.key.no}</th>
              <th scope="col">{t.tests.key.type}</th>
              <th scope="col">{t.tests.correct.inUse}</th>
              <th scope="col" className="kc-new">{t.tests.correct.newAnswer}</th>
              <th scope="col"><span className="sr-only">{t.tests.correct.change}</span></th>
            </tr>
          </thead>
          <tbody>
            {questions.map(({ number, questionType }) => {
              const problem = problems.get(number);
              const isChanged = changed.includes(number);
              return (
                <tr key={number} className={isChanged ? `is-changed${problem ? ' is-bad' : ''}` : undefined}>
                  <th scope="row">{number}</th>
                  <td className="muted">{t.tests.questionTypes[questionType]}</td>
                  <td className="kc-ans">{stored.get(number)}</td>
                  <td>
                    <input
                      type="text"
                      aria-label={t.tests.correct.newFor(number)}
                      value={drafts[number] ?? stored.get(number) ?? ''}
                      aria-invalid={problem ? true : undefined}
                      aria-describedby={problem ? `kc-err-${number}` : undefined}
                      onChange={(e) => onDraft(number, e.target.value)}
                    />
                    {problem && <span className="kc-err" id={`kc-err-${number}`}>{problem}</span>}
                  </td>
                  <td>
                    {isChanged && (
                      <div className="kc-row-end">
                        <span className={`kc-mark${problem ? ' is-bad' : ''}`}>{problem ? t.tests.correct.needsFix : t.tests.correct.isChanged}</span>
                        <button type="button" className="secondary" aria-label={t.tests.correct.undoFor(number)} onClick={() => onUndo(number)}>{t.tests.correct.undo}</button>
                      </div>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="kc-bar" role="group" aria-label={t.tests.correct.bar}>
        <strong role="status">{summary}</strong>
        <div className="row-actions">
          <button type="button" className="plain" onClick={onCancel}>{t.common.cancel}</button>
          <button type="button" className="kc-go" disabled={changed.length === 0 || bad.length > 0} onClick={onSave}>{t.tests.correct.save}</button>
        </div>
      </div>
    </section>
  );
}

function SaveDialog({ changes, submitted, pending, error, onSave, onBack, onDiscard, onReload }: {
  changes: Change[];
  submitted: number;
  pending: boolean;
  error: Error | null;
  onSave: () => void;
  onBack: () => void;
  onDiscard: () => void;
  onReload: () => void;
}) {
  const { t } = useI18n();
  const c = t.tests.correct;
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current;
    el?.showModal();
    return () => el?.close();
  }, []);
  const conflict = error instanceof ApiError && error.code === 'key_changed';
  // Only a server error is sure to have rolled back. A lost connection may hide a save that worked.
  const problem = conflict ? c.conflictBody : error instanceof ApiError && error.status >= 500 ? c.failedBody : error ? errorText(error, t.errors) : null;
  const title = pending ? (submitted > 0 ? c.working(submitted) : c.saving) : conflict ? c.conflictTitle : error ? c.failedTitle : submitted > 0 ? c.askTitle(submitted) : c.askTitleNone;
  return (
    <dialog
      ref={ref}
      className="confirm kc-dialog"
      aria-labelledby="kc-dialog-title"
      onCancel={(e) => {
        e.preventDefault();
        if (!pending) onBack();
      }}
    >
      <div>
        <h2 id="kc-dialog-title">{title}</h2>
        {problem && !pending && <p className="alert" role="alert"><Icon name="close" /><span>{problem}</span></p>}
        <ul className="kc-diff">
          {changes.map((change) => (
            <li key={change.number}>
              <b>{c.question(change.number)}</b>
              <s>{change.before}</s>
              <Icon name="arrow" />
              <span>{change.answers.join('; ')}</span>
            </li>
          ))}
        </ul>
        {pending ? (
          <div className="loading" role="status">
            <span className="loading-lines" aria-hidden="true"><i /><i /><i /></span>
            <span>{c.keepOpen}</span>
          </div>
        ) : (
          <p>{conflict ? c.conflictNext : error ? c.failedNext : submitted > 0 ? c.askBody(submitted) : c.askBodyNone}</p>
        )}
      </div>
      <div className="confirm-actions">
        {pending ? (
          <button type="button" className="kc-go" disabled>{submitted > 0 ? c.workingShort : c.saving}</button>
        ) : conflict ? (
          <>
            <button type="button" className="secondary" onClick={onDiscard}>{c.discard}</button>
            <button type="button" className="kc-go" onClick={onReload}>{c.reload}</button>
          </>
        ) : (
          <>
            <button type="button" className="secondary" onClick={onBack}>{c.back}</button>
            <button type="button" className="kc-go" onClick={onSave}>{error ? c.retry : submitted > 0 ? c.saveN(submitted) : c.saveNone}</button>
          </>
        )}
      </div>
    </dialog>
  );
}

function History({ corrections, justSaved }: { corrections: Correction[]; justSaved?: number }) {
  const { t } = useI18n();
  const dateTime = useDateTime();
  const c = t.tests.correct;
  if (corrections.length === 0) return <div className="kc-empty"><Empty title={c.noneTitle}>{c.noneBody}</Empty></div>;
  const open = justSaved ?? corrections.find((x) => x.scoreChanged > 0)?.version;
  return corrections.map((x) => (
    <details key={x.version} className="kc-entry" open={x.version === open}>
      <summary>
        <strong>{dateTime(x.approvedAt)}</strong>
        <strong>{c.questions(x.questions)}</strong>
        <span className="kc-nums">
          <span>{c.regraded} <b>{c.attempts(x.regraded)}</b></span>
          <span><b>{c.attempts(x.scoreChanged)}</b> {c.scoreChanged}</span>
        </span>
        <span className="kc-sign"><Icon name="arrow" /></span>
      </summary>
      {x.attempts.length === 0 ? (
        <p className="kc-none">{c.zeroTitle}<span>{c.zeroBody}</span></p>
      ) : (
        <ChangedAttempts attempts={x.attempts} />
      )}
    </details>
  ));
}

function ChangedAttempts({ attempts }: { attempts: Correction['attempts'] }) {
  const { t } = useI18n();
  const dateTime = useDateTime();
  const c = t.tests.correct;
  const band = attempts.some((a) => a.before.band !== undefined || a.after.band !== undefined);
  // Two assignments to one class share a title, so only then the opening time tells them apart.
  const twin = (a: Correction['attempts'][number]) => attempts.some((b) => b.assignmentTitle === a.assignmentTitle && b.assignmentId !== a.assignmentId);
  return (
    <div className="table-scroll" tabIndex={0} role="region" aria-label={c.scoreTable}>
      <table className="key-table kc-scores">
        <thead>
          <tr>
            <th scope="col">{c.student}</th>
            <th scope="col">{c.assignment}</th>
            <th scope="col">{c.attempt}</th>
            <th scope="col">{t.result.correct}</th>
            {band && <th scope="col">{c.band}</th>}
            <th scope="col">{c.delta}</th>
            <th scope="col"><span className="sr-only">{c.work}</span></th>
          </tr>
        </thead>
        <tbody>
          {attempts.map((a) => {
            const delta = a.after.correct - a.before.correct;
            return (
              <tr key={a.attemptId}>
                <th scope="row">{a.studentName}</th>
                <td>{a.assignmentTitle}{twin(a) && <span className="muted"> · {dateTime(a.assignmentOpensAt)}</span>}</td>
                <td className="kc-num">{c.nth(a.attemptNumber)}</td>
                <td className="kc-num"><span className="kc-was">{a.before.correct}/{a.before.total}</span> → <span className="kc-now">{a.after.correct}/{a.after.total}</span></td>
                {band && <td className="kc-num"><span className="kc-was">{a.before.band}</span> → <span className="kc-now">{a.after.band}</span></td>}
                <td><span className={`kc-delta${delta < 0 ? ' is-down' : ''}`}>{delta < 0 ? `−${-delta}` : `+${delta}`}</span></td>
                <td className="kc-open"><Link to={`/assignments/${a.assignmentId}/attempts/${a.attemptId}`} aria-label={c.openFor(a.studentName, a.attemptNumber)} viewTransition>{c.open}</Link></td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
