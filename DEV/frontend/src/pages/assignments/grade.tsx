import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Link, useBlocker, useParams, useSearchParams } from 'react-router';
import { ErrorAlert, Icon, Loading, PageHead, useConfirm, type ConfirmRequest } from '../../components/ui';
import { ApiError } from '../../lib/api';
import { CAUSES, examApi, pollExplanations, type Cause, type ReviewItem, type TeacherReviewView } from '../../lib/exam-api';
import { useI18n } from '../../lib/i18n';
import { ReviewList } from '../exam/review-list';
import { useDateTime } from './list';

const MAX_COMMENT = 2000;

type Status = 'saving' | 'saved' | 'saveFailed' | 'deleting' | 'deleteFailed';
/** A cause just picked, or null to clear it, and how its save went. Gone once a new cause is saved. */
type CausePick = {
  cause: Cause | null;
  state: 'saving' | 'cleared' | 'failed';
  /** When the server's answer was lost: whether it saved is unknown until a later read. */
  lostAt?: number;
};

const put = <T,>(n: number, value: T | undefined) => ({ [n]: _old, ...rest }: Record<number, T>): Record<number, T> =>
  value === undefined ? rest : { ...rest, [n]: value };

/** A teacher reads one finished attempt, comments on its questions and tags wrong ones with a cause, released or not. */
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
  const [picks, setPicks] = useState<Record<number, CausePick>>({});
  const setDraft = (n: number, text: string | undefined) => setDrafts(put(n, text));
  const setStatus = (n: number, status: Status | undefined) => setStatuses(put(n, status));
  const setPick = (n: number, pick: CausePick | undefined) => setPicks(put(n, pick));
  const queryKey = ['teacher-review', attemptId];
  const reload = () => void client.invalidateQueries({ queryKey });
  const show = async (n: number, change: Partial<ReviewItem>) => {
    const loading = client.isFetching({ queryKey }) > 0;
    await client.cancelQueries({ queryKey }); // an older answer must not land on top of this one
    client.setQueryData<TeacherReviewView>(queryKey, (old) =>
      old && 'items' in old ? { ...old, items: old.items.map((i) => (i.number === n ? { ...i, ...change } : i)) } : old,
      { updatedAt: client.getQueryState(queryKey)?.dataUpdatedAt }); // stays the time of the last real read
    if (loading) reload(); // another question may be waiting for the answer just dropped
  };
  // The change may have reached the server even when its answer did not: show what the student really sees.
  const fail = (n: number, status: Status) => {
    setStatus(n, status);
    reload();
  };
  const save = useMutation({
    mutationFn: ({ n, text }: { n: number; text: string }) => examApi.saveComment(attemptId, n, text),
    onMutate: ({ n }) => setStatus(n, 'saving'),
    onSuccess: async (saved, { n }) => {
      await show(n, { comment: { text: saved.comment, updatedAt: saved.updatedAt } });
      setDraft(n, undefined);
      setStatus(n, 'saved');
    },
    onError: (_error, { n }) => fail(n, 'saveFailed'),
  });
  const remove = useMutation({
    mutationFn: (n: number) => examApi.deleteComment(attemptId, n),
    onMutate: (n) => setStatus(n, 'deleting'),
    onSuccess: async (_done, n) => {
      await show(n, { comment: null });
      setStatus(n, undefined);
    },
    onError: (_error, n) => fail(n, 'deleteFailed'),
  });
  const tag = useMutation({
    mutationFn: async ({ n, cause }: { n: number; cause: Cause | null }) => {
      if (cause) await examApi.saveCause(attemptId, n, cause);
      else await examApi.deleteCause(attemptId, n);
    },
    onMutate: ({ n, cause }) => setPick(n, { cause, state: 'saving' }),
    onSuccess: async (_done, { n, cause }) => {
      await show(n, { cause });
      setPick(n, cause ? undefined : { cause, state: 'cleared' });
    },
    onError: (error, { n, cause }) => {
      const refused = error instanceof ApiError && error.status < 500; // a gateway can fail after the server saved
      setPick(n, { cause, state: 'failed', ...(refused ? {} : { lostAt: Date.now() }) });
      reload();
    },
  });
  const review = useQuery({
    queryKey,
    queryFn: () => examApi.teacherReview(attemptId),
    refetchInterval: (q) => pollExplanations(q.state.data),
  });
  const items = review.data && 'items' in review.data ? review.data.items : [];
  const unsaved = items.some((i) => i.number in drafts && drafts[i.number] !== (i.comment?.text ?? ''));
  const commenting = Object.values(statuses).some((s) => s === 'saving' || s === 'deleting');
  const busy = commenting || Object.values(picks).some((p) => p.state === 'saving');
  const failures = items.map((i) => pickFailure(i, picks[i.number], review.dataUpdatedAt));
  const failed = failures.includes('failed') || items.some((i) => i.comment && statuses[i.number] === 'deleteFailed');
  const atRisk = unsaved || busy;
  // Read again while the question is open: a save can end, well or badly, before the teacher answers.
  const [leaveTitle, leaveBody]: [string, string] = unsaved || commenting ? [t.grade.leaveTitle, busy ? t.grade.leaveBusy : t.grade.leaveBody]
    : busy ? [t.grade.leaveBusyTitle, t.grade.leaveBusy]
      : failed ? [t.grade.leaveFailedTitle, t.grade.leaveFailed]
        : failures.includes('unsure') ? [t.grade.leaveUnsureTitle, t.grade.leaveUnsure]
        : [t.grade.leaveSavedTitle, t.grade.leaveSaved];
  const blocker = useBlocker(({ currentLocation, nextLocation }) => atRisk && currentLocation.pathname !== nextLocation.pathname);
  useEffect(() => {
    if (blocker.state === 'blocked') ask({ title: leaveTitle, body: leaveBody, action: t.grade.leaveYes, run: blocker.proceed, cancel: blocker.reset });
  }, [blocker, ask, leaveTitle, leaveBody, t]);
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
          <div className="fb-zone">
            {!item.correct && (
              <CausePicker item={item} pick={picks[item.number]} readAt={review.dataUpdatedAt} onPick={(cause) => tag.mutate({ n: item.number, cause })} />
            )}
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
          </div>
        )}
      />
      {dialog}
    </div>
  );
}

/** An error whose change is there after all was only a lost answer. */
const pickFailure = (item: ReviewItem, pick: CausePick | undefined, readAt: number) => {
  if (pick?.state !== 'failed' || pick.cause === item.cause) return undefined;
  return pick.lostAt !== undefined && readAt <= pick.lostAt ? 'unsure' : 'failed';
};

function CausePicker({ item, pick, readAt, onPick }: { item: ReviewItem; pick: CausePick | undefined; readAt: number; onPick: (cause: Cause | null) => void }) {
  const { t } = useI18n();
  const g = t.grade;
  const n = item.number;
  const group = useRef<HTMLDivElement>(null);
  const saving = pick?.state === 'saving';
  const failure = pickFailure(item, pick, readAt);
  const cause = saving ? pick.cause : item.cause;
  const [focused, setFocused] = useState<Cause>();
  const stop = focused ?? cause ?? CAUSES[0]; // one Tab stop; the arrows move inside the group without saving
  const focus = (c: Cause) => group.current?.querySelectorAll('button')[CAUSES.indexOf(c)]?.focus();
  const move = (e: KeyboardEvent, from: number) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    const next = step && CAUSES[(from + step + CAUSES.length) % CAUSES.length];
    if (!next) return;
    e.preventDefault();
    focus(next);
  };
  return (
    <div className="fb-part">
      <div className="fb-line">
        <h3 id={`cause-${n}`}>{t.review.cause}</h3>
        {saving ? <span className="fb-ok" role="status">{g.saving}</span>
          : cause ? (
            <button type="button" className="fb-clear" aria-label={g.causeClearFor(n)} onClick={() => { focus(cause); onPick(null); }}>{g.causeClear}</button>
          ) : pick?.state === 'cleared' ? <span className="fb-ok" role="status"><Icon name="check" size={16} />{g.causeCleared}</span>
            : <span className="muted">{g.causeHint}</span>}
      </div>
      {failure && (
        <p className="alert" role="alert"><Icon name="close" /><span>{failure === 'unsure' ? g.causeUnsure : item.cause ? g.causeFailed(t.causes[item.cause]) : g.causeFailedNone}</span></p>
      )}
      <div className="fb-causes" role="radiogroup" aria-labelledby={`cause-${n}`} ref={group} onBlur={() => setFocused(undefined)}>
        {CAUSES.map((c, i) => (
          // aria-disabled, not disabled: the focus must stay here while the choice is saved.
          <button key={c} type="button" role="radio" aria-checked={c === cause} aria-disabled={saving} tabIndex={c === stop ? 0 : -1}
            onFocus={() => setFocused(c)} onKeyDown={(e) => move(e, i)} onClick={() => { if (!saving && c !== cause) onPick(c); }}>
            {c === cause && <Icon name="check" size={16} />}{t.causes[c]}
          </button>
        ))}
      </div>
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
    );
  }
  return (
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
              onClick={() => ask({ title: g.deleteTitle(n), body: g.deleteBody(student, item.cause !== null), action: g.deleteYes, run: onDelete })}>
              {g.delete}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
