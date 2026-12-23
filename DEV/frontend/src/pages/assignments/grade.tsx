import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { Link, useBlocker, useParams, useSearchParams } from 'react-router';
import { ErrorAlert, Icon, Loading, PageHead, useConfirm, type ConfirmRequest } from '../../components/ui';
import { examApi, pollExplanations, type ReviewItem, type TeacherReviewView } from '../../lib/exam-api';
import { useI18n } from '../../lib/i18n';
import { ReviewList } from '../exam/review-list';
import { useDateTime } from './list';

const MAX_COMMENT = 2000;

type Status = 'saving' | 'saved' | 'saveFailed' | 'deleting' | 'deleteFailed';

/** A teacher reads one finished attempt and comments on its questions, released or not. */
export function GradePage() {
  const { attemptId = '' } = useParams();
  return <Grade key={attemptId} attemptId={attemptId} />; // a new page per attempt: no text or save state can cross over
}

function Grade({ attemptId }: { attemptId: string }) {
  const { id = '' } = useParams();
  const [params] = useSearchParams();
  const { t } = useI18n();
  const { ask, dialog } = useConfirm();
  const client = useQueryClient();
  // Kept here, by question, so unsaved text and the outcome of a save survive a change of filter or page.
  const [drafts, setDrafts] = useState<Record<number, string>>({});
  const [statuses, setStatuses] = useState<Record<number, Status>>({});
  const setDraft = (n: number, text: string | undefined) =>
    setDrafts(({ [n]: _old, ...rest }) => (text === undefined ? rest : { ...rest, [n]: text }));
  const setStatus = (n: number, status: Status | undefined) =>
    setStatuses(({ [n]: _old, ...rest }) => (status === undefined ? rest : { ...rest, [n]: status }));
  const show = async (n: number, comment: ReviewItem['comment']) => {
    const queryKey = ['teacher-review', attemptId];
    await client.cancelQueries({ queryKey }); // an older answer must not land on top of this one
    client.setQueryData<TeacherReviewView>(queryKey, (old) =>
      old && 'items' in old ? { ...old, items: old.items.map((i) => (i.number === n ? { ...i, comment } : i)) } : old);
  };
  // The change may have reached the server even when its answer did not: show what the student really sees.
  const fail = (n: number, status: Status) => {
    setStatus(n, status);
    void client.invalidateQueries({ queryKey: ['teacher-review', attemptId] });
  };
  const save = useMutation({
    mutationFn: ({ n, text }: { n: number; text: string }) => examApi.saveComment(attemptId, n, text),
    onMutate: ({ n }) => setStatus(n, 'saving'),
    onSuccess: async (saved, { n }) => {
      await show(n, { text: saved.comment, updatedAt: saved.updatedAt });
      setDraft(n, undefined);
      setStatus(n, 'saved');
    },
    onError: (_error, { n }) => fail(n, 'saveFailed'),
  });
  const remove = useMutation({
    mutationFn: (n: number) => examApi.deleteComment(attemptId, n),
    onMutate: (n) => setStatus(n, 'deleting'),
    onSuccess: async (_done, n) => {
      await show(n, null);
      setStatus(n, undefined);
    },
    onError: (_error, n) => fail(n, 'deleteFailed'),
  });
  const review = useQuery({
    queryKey: ['teacher-review', attemptId],
    queryFn: () => examApi.teacherReview(attemptId),
    refetchInterval: (q) => pollExplanations(q.state.data),
  });
  const items = review.data && 'items' in review.data ? review.data.items : [];
  const unsaved = items.some((i) => i.number in drafts && drafts[i.number] !== (i.comment?.text ?? ''));
  const busy = Object.values(statuses).some((s) => s === 'saving' || s === 'deleting');
  const atRisk = unsaved || busy;
  const blocker = useBlocker(({ currentLocation, nextLocation }) => atRisk && currentLocation.pathname !== nextLocation.pathname);
  useEffect(() => {
    if (blocker.state === 'blocked') ask({ title: t.grade.leaveTitle, body: busy ? t.grade.leaveBusy : t.grade.leaveBody, action: t.grade.leaveYes, run: blocker.proceed, cancel: blocker.reset });
  }, [blocker, ask, busy, t]);
  useEffect(() => {
    if (!atRisk) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [atRisk]);
  const student = params.get('s');
  const back = (
    <Link className="back-link" to={`/assignments/${id}${student ? `?tab=students&s=${student}` : ''}`} viewTransition>
      <Icon name="back" /><span>{t.grade.back}</span>
    </Link>
  );
  const data = review.data;
  // Only a first load can fail the page: a failed refetch must not take unsaved text away.
  if (!data) {
    if (review.isPending) return <Loading />;
    return (
      <>
        <PageHead title={t.grade.title} />
        <ErrorAlert error={review.error} />
        <button type="button" className="auto" onClick={() => void review.refetch()}>{t.result.retry}</button>
      </>
    );
  }
  if (!('items' in data)) {
    return (
      <>
        {back}
        <PageHead title={t.grade.notFinal} lede={t.grade.notFinalWhy} />
      </>
    );
  }
  const name = data.student.name;
  return (
    <div className="res rev">
      {back}
      <div className="fb-hero">
        <header className="rev-hero">
          <div>
            <p className="eyebrow">{data.testTitle}</p>
            <h1>{name}</h1>
          </div>
          <p className="rev-score"><b>{`${data.items.filter((i) => i.correct).length}/${data.items.length}`}</b> {t.review.correctWord}</p>
        </header>
        <p className={`res-updated${data.released ? '' : ' is-off'}`} role="note">
          <strong>{data.released ? t.grade.released : t.grade.hidden}</strong>
          <span>{data.released ? t.grade.releasedWhy(name) : t.grade.hiddenWhy(name)}</span>
        </p>
      </div>
      <ReviewList
        items={data.items}
        label={t.grade.filter}
        editor={(item) => (
          <CommentBox
            item={item}
            student={name}
            draft={drafts[item.number]}
            onDraft={(text) => setDraft(item.number, text)}
            status={statuses[item.number]}
            onReset={() => setStatus(item.number, undefined)}
            onSave={(text) => save.mutate({ n: item.number, text })}
            onDelete={() => remove.mutate(item.number)}
            ask={ask}
          />
        )}
      />
      {dialog}
    </div>
  );
}

function CommentBox({ item, student, draft, onDraft, status, onReset, onSave, onDelete, ask }: {
  item: ReviewItem;
  student: string;
  /** The text being written; undefined while the box is closed. */
  draft: string | undefined;
  onDraft: (text: string | undefined) => void;
  status: Status | undefined;
  onReset: () => void;
  onSave: (text: string) => void;
  onDelete: () => void;
  ask: (request: ConfirmRequest) => void;
}) {
  const { t, lang } = useI18n();
  const g = t.grade;
  const dateTime = useDateTime();
  const n = item.number;
  const opener = useRef<HTMLButtonElement>(null);
  // Saving, cancelling or deleting removes the focused button, so the one that replaces it takes the focus,
  // unless the teacher is writing elsewhere by now.
  const mode = draft === undefined ? (item.comment ? 'text' : 'empty') : 'open';
  const before = useRef(mode);
  useEffect(() => {
    if (before.current !== mode && document.activeElement === document.body) opener.current?.focus();
    before.current = mode;
  }, [mode]);
  const open = () => {
    onReset();
    onDraft(item.comment?.text ?? '');
  };

  if (draft !== undefined) {
    const length = [...draft.trim()].length; // characters, as the server counts them
    const over = length - MAX_COMMENT;
    const saving = status === 'saving';
    const number = (v: number) => v.toLocaleString(lang);
    return (
      <div className="fb-zone">
        <div className="fb-part">
          <div className="fb-line">
            <h3>{item.comment ? g.editing : g.comment}</h3>
            <span className={over > 0 ? 'fb-bad' : 'muted'}>{g.count(number(length), number(MAX_COMMENT))}</span>
          </div>
          <textarea
            rows={4}
            aria-label={g.field(n)}
            aria-invalid={over > 0 || undefined}
            autoFocus
            disabled={saving}
            value={draft}
            onChange={(e) => onDraft(e.target.value)}
          />
          {over > 0 && <p className="fb-bad" role="alert">{g.tooLong(number(over))}</p>}
          {status === 'saveFailed' && <p className="alert" role="alert"><Icon name="close" /><span>{g.saveFailed}</span></p>}
          <div className="row-actions end">
            <button type="button" className="secondary" disabled={saving} onClick={() => { onReset(); onDraft(undefined); }}>{t.common.cancel}</button>
            <button type="button" className="kc-go" disabled={saving || length === 0 || over > 0} onClick={() => onSave(draft)}>
              {saving ? g.saving : status === 'saveFailed' ? t.result.retry : g.save}
            </button>
          </div>
        </div>
      </div>
    );
  }
  return (
    <div className="fb-zone">
      <div className="fb-part">
        <div className="fb-line">
          <h3>{g.comment}</h3>
          {!item.comment ? (
            <button type="button" className="secondary" aria-label={g.writeFor(n)} ref={opener} onClick={open}><Icon name="pen" />{g.write}</button>
          ) : status === 'saved' ? (
            <span className="fb-ok" role="status"><Icon name="check" size={16} />{g.saved}</span>
          ) : (
            <span className="muted">{g.savedAt(dateTime(item.comment.updatedAt))}</span>
          )}
        </div>
        {item.comment && (
          <>
            <p className="fb-text">{item.comment.text}</p>
            {status === 'deleteFailed' && <p className="alert" role="alert"><Icon name="close" /><span>{g.deleteFailed}</span></p>}
            <div className="row-actions">
              <button type="button" className="secondary" aria-label={g.editFor(n)} ref={opener} disabled={status === 'deleting'} onClick={open}>{g.edit}</button>
              <button type="button" className="danger" aria-label={g.deleteFor(n)} disabled={status === 'deleting'}
                onClick={() => ask({ title: g.deleteTitle(n), body: g.deleteBody(student), action: g.deleteYes, run: onDelete })}>
                {g.delete}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
