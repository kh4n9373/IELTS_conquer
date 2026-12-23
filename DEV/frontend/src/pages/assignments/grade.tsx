import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router';
import { ErrorAlert, Icon, Loading, PageHead, useConfirm, type ConfirmRequest } from '../../components/ui';
import { examApi, pollExplanations, type ReviewItem, type TeacherReviewView } from '../../lib/exam-api';
import { useI18n } from '../../lib/i18n';
import { ReviewList } from '../exam/review-list';
import { useDateTime } from './list';

const MAX_COMMENT = 2000;

/** A teacher reads one finished attempt and comments on its questions, released or not. */
export function GradePage() {
  const { id = '', attemptId = '' } = useParams();
  const [params] = useSearchParams();
  const { t } = useI18n();
  const { ask, dialog } = useConfirm();
  // Kept here, by question, so unsaved text survives a change of filter or page.
  const [drafts, setDrafts] = useState<Record<number, string>>({});
  const review = useQuery({
    queryKey: ['teacher-review', attemptId],
    queryFn: () => examApi.teacherReview(attemptId),
    refetchInterval: (q) => pollExplanations(q.state.data),
  });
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
            attemptId={attemptId}
            student={name}
            draft={drafts[item.number]}
            onDraft={(text) => setDrafts(({ [item.number]: _old, ...rest }) => (text === undefined ? rest : { ...rest, [item.number]: text }))}
            ask={ask}
          />
        )}
      />
      {dialog}
    </div>
  );
}

function CommentBox({ item, attemptId, student, draft, onDraft, ask }: {
  item: ReviewItem;
  attemptId: string;
  student: string;
  /** The text being written; undefined while the box is closed. */
  draft: string | undefined;
  onDraft: (text: string | undefined) => void;
  ask: (request: ConfirmRequest) => void;
}) {
  const { t, lang } = useI18n();
  const g = t.grade;
  const dateTime = useDateTime();
  const client = useQueryClient();
  const zone = useRef<HTMLDivElement>(null);
  // Closing the box removes the focused button, so the button that replaces it takes the focus.
  const [refocus, setRefocus] = useState(false);
  const n = item.number;

  const show = async (comment: ReviewItem['comment']) => {
    const queryKey = ['teacher-review', attemptId];
    await client.cancelQueries({ queryKey }); // an older answer must not land on top of this one
    client.setQueryData<TeacherReviewView>(queryKey, (old) =>
      old && 'items' in old ? { ...old, items: old.items.map((i) => (i.number === n ? { ...i, comment } : i)) } : old);
  };
  const save = useMutation({
    mutationFn: (text: string) => examApi.saveComment(attemptId, n, text),
    onSuccess: async (saved) => {
      await show({ text: saved.comment, updatedAt: saved.updatedAt });
      const at = document.activeElement;
      setRefocus(at === document.body || !!zone.current?.contains(at)); // not when writing elsewhere by now
      onDraft(undefined);
    },
  });
  const remove = useMutation({
    mutationFn: () => examApi.deleteComment(attemptId, n),
    onSuccess: async () => {
      save.reset();
      await show(null);
      setRefocus(true);
    },
  });
  const open = () => {
    save.reset();
    remove.reset();
    onDraft(item.comment?.text ?? '');
  };

  if (draft !== undefined) {
    const length = [...draft.trim()].length; // characters, as the server counts them
    const over = length - MAX_COMMENT;
    const number = (v: number) => v.toLocaleString(lang);
    return (
      <div className="fb-zone" ref={zone}>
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
            disabled={save.isPending}
            value={draft}
            onChange={(e) => onDraft(e.target.value)}
          />
          {over > 0 && <p className="fb-bad" role="alert">{g.tooLong(number(over))}</p>}
          {save.isError && <p className="alert" role="alert"><Icon name="close" /><span>{g.saveFailed}</span></p>}
          <div className="row-actions end">
            <button type="button" className="secondary" disabled={save.isPending} onClick={() => { save.reset(); setRefocus(true); onDraft(undefined); }}>{t.common.cancel}</button>
            <button type="button" className="kc-go" disabled={save.isPending || length === 0 || over > 0} onClick={() => save.mutate(draft)}>
              {save.isPending ? g.saving : save.isError ? t.result.retry : g.save}
            </button>
          </div>
        </div>
      </div>
    );
  }
  return (
    <div className="fb-zone" ref={zone}>
      <div className="fb-part">
        <div className="fb-line">
          <h3>{g.comment}</h3>
          {!item.comment ? (
            <button type="button" className="secondary" aria-label={g.writeFor(n)} autoFocus={refocus} onClick={open}><Icon name="pen" />{g.write}</button>
          ) : save.isSuccess ? (
            <span className="fb-ok" role="status"><Icon name="check" size={16} />{g.saved}</span>
          ) : (
            <span className="muted">{g.savedAt(dateTime(item.comment.updatedAt))}</span>
          )}
        </div>
        {item.comment && (
          <>
            <p className="fb-text">{item.comment.text}</p>
            {remove.isError && <p className="alert" role="alert"><Icon name="close" /><span>{g.deleteFailed}</span></p>}
            <div className="row-actions">
              <button type="button" className="secondary" aria-label={g.editFor(n)} autoFocus={refocus} disabled={remove.isPending} onClick={open}>{g.edit}</button>
              <button type="button" className="danger" aria-label={g.deleteFor(n)} disabled={remove.isPending}
                onClick={() => ask({ title: g.deleteTitle(n), body: g.deleteBody(student), action: g.deleteYes, run: () => remove.mutate() })}>
                {g.delete}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
