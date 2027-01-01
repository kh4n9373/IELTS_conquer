import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { Link } from 'react-router';
import { Empty, ErrorAlert, Icon, LiveInput, Loading } from '../../components/ui';
import { useI18n } from '../../lib/i18n';
import { testsApi, type KeyItem, type SectionQuestion } from '../../lib/tests-api';
import { detailKey, useTest } from './editor';
import { KeyFileNote, KeyFilePanel, PickKeyFile, useKeyFile } from './key-file';
import { PublishedKey } from './key-published';
import { unconfirmedAnswers } from './structure';
import { forgetAnswers, savingAnswer, unsavedAnswers, useUnsaved } from './unsaved';

const keyQuery = (id: string) => ['test', id, 'key'] as const;
const readinessQuery = (id: string) => ['test', id, 'readiness'] as const;

/** Answers are edited as one text box: several accepted answers are separated by semicolons. */
const toAnswers = (text: string) => text.split(';').map((a) => a.trim()).filter(Boolean);

export function KeyPage() {
  return useTest().test.status === 'draft' ? <DraftKey /> : <PublishedKey />;
}

function DraftKey() {
  const { t } = useI18n();
  const { test } = useTest();
  const client = useQueryClient();
  const key = useQuery({ queryKey: keyQuery(test.id), queryFn: () => testsApi.getKey(test.id) });

  const refresh = () => {
    client.invalidateQueries({ queryKey: keyQuery(test.id) });
    client.invalidateQueries({ queryKey: readinessQuery(test.id) });
    // A question may be gone or have another number: the page can have missed the answer to a save of step 2.
    // Not a refetch of the query: one that fails would put an error in place of this page.
    const updated = () => client.getQueryState(detailKey(test.id))?.dataUpdatedAt;
    const before = updated();
    testsApi.get(test.id).then((fresh) => { if (updated() === before) client.setQueryData(detailKey(test.id), fresh); }, () => {});
  };
  const action = useMutation({
    mutationFn: async (run: () => Promise<unknown>) => run(),
    // Also after a refusal, so a changed answer is on screen before the teacher tries again.
    onSettled: () => refresh(),
  });
  const [skipped, setSkipped] = useState<number[]>([]);
  const run = (work: () => Promise<unknown>) => {
    setSkipped([]);
    action.mutate(work);
  };

  const items = new Map<string, KeyItem>((key.data?.items ?? []).map((i) => [i.questionId, i]));
  const questions = test.sections.flatMap((s) => s.questions).sort((a, b) => a.number - b.number);
  const filled = (id: string) => (items.get(id)?.answers.length ?? 0) > 0;
  // A flagged row needs another look even if it was reviewed before, and publishing stays blocked.
  const isDone = (id: string) => Boolean(items.get(id)?.reviewed && !items.get(id)?.flagged && filled(id));
  const reviewed = questions.filter((q) => isDone(q.id)).length;
  const reviewable = questions.filter((q) => filled(q.id) && !items.get(q.id)?.reviewed && !items.get(q.id)?.flagged);
  // A box keeps what it shows while it has the focus. Pressing a button takes the focus away and shows the newer
  // answer only then, so the answer to approve is the one that was there when the press began.
  const pressed = useRef<{ id: string; text: string } | null>(null);
  const notePress = () => {
    const el = document.activeElement;
    pressed.current = el instanceof HTMLInputElement && el.dataset.question ? { id: el.dataset.question, text: el.value } : null;
  };
  const shown = ({ id, number }: SectionQuestion) => {
    const answers = items.get(id)?.answers ?? [];
    const seen = pressed.current;
    return { id, number, answers: seen?.id === id && seen.text !== answers.join('; ') ? toAnswers(seen.text) : answers };
  };
  const approve = (some: SectionQuestion[], send: () => Promise<unknown>) =>
    run(async () => {
      await send();
      forgetAnswers(test.id, some.map((q) => q.id));
    });
  // Approving all at once does not say that an answer just typed in step 2 is no longer wanted.
  const reviewClean = () => {
    const typed = unconfirmedAnswers(test.id);
    const differs = (q: SectionQuestion) => typed.has(q.id) && typed.get(q.id)!.join('; ') !== shown(q).answers.join('; ');
    const same = reviewable.filter((q) => !differs(q));
    const answers = same.map(shown);
    if (same.length > 0) approve(same, () => testsApi.reviewKey(test.id, answers));
    setSkipped(reviewable.filter(differs).map((q) => q.number));
  };

  // What was typed in a row's box and is not saved, by question id: a number can move to another question.
  // Review always approves the stored answer, so it stays off while there is any or one is being saved.
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(0);
  const setDraft = (id: string, text: string | null) =>
    setDrafts((d) => {
      const { [id]: _gone, ...rest } = d;
      return text === null ? rest : { ...rest, [id]: text };
    });
  const keyFile = useKeyFile(
    test.id,
    keyQuery(test.id),
    () => [...new Set([...Object.keys(drafts), ...unconfirmedAnswers(test.id).keys(), ...unsavedAnswers(test.id)])],
    refresh,
  );
  const unsettled = saving > 0 || keyFile.read.isPending || questions.some((q) => q.id in drafts);

  const unsaved = useUnsaved(test);
  const failed = unsaved.answers.filter((a) => a.failed).map((a) => a.number);

  const commitAnswer = ({ id, number }: SectionQuestion) => {
    const text = drafts[id];
    if (text === undefined) return; // only looked at: the box may show an older answer than the stored one
    const answers = toAnswers(text);
    // An empty box goes back to what is stored. Answers cannot be cleared.
    // The answer already shown is sent like any other: another one, sent before, may still be on its way.
    if (answers.length === 0) return setDraft(id, null);
    setSaving((n) => n + 1);
    const ended = savingAnswer(test.id, { id, number });
    run(async () => {
      try {
        await testsApi.putKeyItems(test.id, { items: [{ id, number, answers }] }).then(
          () => ended(false),
          (error: unknown) => {
            ended(true);
            throw error;
          },
        );
        await client.invalidateQueries({ queryKey: keyQuery(test.id) });
      } finally {
        setSaving((n) => n - 1);
        // An answer typed since this one was sent stays.
        setDrafts((d) => {
          const { [id]: now, ...rest } = d;
          return now === text ? rest : d;
        });
      }
    });
  };
  if (key.isPending) return <Loading />;

  return (
    <section className="panel" aria-label={t.tests.key.area} onPointerDownCapture={notePress} onKeyDownCapture={() => { pressed.current = null; }}>
        <div className="panel-head">
          <strong className="big">{t.tests.key.reviewed(reviewed, questions.length)}</strong>
          <div className="row-actions">
            {questions.length > 0 && !keyFile.file && !keyFile.result && <PickKeyFile from={keyFile}>{t.tests.key.file.choose}</PickKeyFile>}
            <button type="button" disabled={reviewable.length === 0 || action.isPending || unsettled} onClick={reviewClean}>
              {t.tests.key.reviewClean}
            </button>
          </div>
        </div>
        <KeyFilePanel
          from={keyFile}
          flagged={questions.filter((q) => filled(q.id) && items.get(q.id)?.flagged).map((q) => q.number)}
          missing={questions.filter((q) => !filled(q.id)).map((q) => q.number)}
        />
        <ErrorAlert error={key.error ?? action.error} />
        {unsaved.questions && unsaved.late && <p className="alert" role="status"><span>{t.tests.unsaved.questions}</span></p>}
        {failed.length > 0 && <p className="alert" role="status"><span>{t.tests.unsaved.answers(failed)}</span></p>}
        {skipped.length > 0 && <p className="alert" role="alert"><span>{t.tests.key.skipped(skipped)}</span></p>}
        {questions.length === 0 && <Empty title={t.tests.key.area}>{t.tests.key.empty}</Empty>}
        {questions.length > 0 && (
          <div className="table-scroll">
            <table className="key-table key-draft">
              <thead>
                <tr>
                  <th scope="col">{t.tests.key.no}</th>
                  <th scope="col">{t.tests.key.type}</th>
                  <th scope="col">{t.tests.key.answer}</th>
                  <th scope="col">{t.tests.key.source}</th>
                  <th scope="col">{t.tests.key.status}</th>
                </tr>
              </thead>
              <tbody>
                {questions.map((q) => {
                  const item = items.get(q.id);
                  const has = filled(q.id);
                  const done = isDone(q.id);
                  const status = done ? t.tests.key.done : !has ? t.tests.key.missing : item?.flagged ? t.tests.key.check : t.tests.key.review;
                  const value = (item?.answers ?? []).join('; ');
                  return (
                    <tr key={q.id} className={!has || item?.flagged ? 'is-flag' : undefined}>
                      <th scope="row">{q.number}</th>
                      <td className="muted">{t.tests.questionTypes[q.questionType]}{q.wordLimit ? ` (${q.wordLimit})` : ''}</td>
                      <td>
                        <LiveInput
                          aria-label={t.tests.key.answerFor(q.number)}
                          data-question={q.id}
                          value={drafts[q.id] ?? value}
                          onEdit={(text) => setDraft(q.id, text)}
                          onLeave={() => commitAnswer(q)}
                        />
                      </td>
                      <td className="muted">
                        {item && has ? `${item.origin === 'text_layer' && !item.sourcePage ? t.tests.key.fromFile : t.tests.key.origin[item.origin]}${item.sourcePage ? `, ${t.tests.key.page(item.sourcePage)}` : ''}` : ''}
                        {item?.note && item.flagged && <span className="key-note"> · {t.tests.key.aiNote}: {item.note}</span>}
                        <KeyFileNote note={keyFile.result?.notes.get(q.id)} question={q} item={item} />
                      </td>
                      <td>
                        <button
                          type="button"
                          className={done ? 'review is-on' : 'secondary review'}
                          aria-label={t.tests.key.reviewLabel(q.number)}
                          aria-pressed={done}
                          disabled={!has || done || action.isPending || unsettled}
                          onClick={() => { const answer = shown(q); approve([q], () => testsApi.reviewAnswer(test.id, answer)); }}
                        >
                          {status}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <div className="row-actions end">
          <Link className="button-link auto" to={`/tests/${test.id}/publish`} viewTransition>
            <span>{t.tests.next}</span>
            <Icon name="arrow" />
          </Link>
        </div>
    </section>
  );
}
