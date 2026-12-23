import { useEffect, useState, type ReactNode } from 'react';
import { Icon } from '../../components/ui';
import type { ReviewItem } from '../../lib/exam-api';
import { useI18n } from '../../lib/i18n';
import '../../styles/result.css';

const PAGE = 10;
type Filter = 'wrong' | 'blank' | 'all';

/** Question cards with filters and pages. `editor` turns them into the teacher's view of the attempt. */
export function ReviewList({ items, label, note, jump, editor }: {
  items: ReviewItem[];
  label: string;
  note?: string;
  /** Question to open on: right answers and later pages are out of sight by default. */
  jump?: number;
  editor?: (item: ReviewItem) => ReactNode;
}) {
  const { t } = useI18n();
  const target = items.findIndex((i) => i.number === jump);
  const [filter, setFilter] = useState<Filter>(target < 0 ? 'wrong' : 'all');
  const [page, setPage] = useState(target < 0 ? 0 : Math.floor(target / PAGE));
  useEffect(() => {
    const card = document.getElementById(`rev-q-${jump}`);
    card?.scrollIntoView();
    card?.focus({ preventScroll: true });
  }, [jump]);

  const rows = items.filter((i) => filter === 'all' || (filter === 'wrong' ? !i.correct : !i.answer));
  const pages = Math.max(1, Math.ceil(rows.length / PAGE));
  const shown = rows.slice(page * PAGE, page * PAGE + PAGE);
  const filters: [Filter, string, number][] = [
    ['wrong', t.result.wrong, items.filter((i) => !i.correct).length],
    ['blank', t.result.blankLabel, items.filter((i) => !i.answer).length],
    ['all', t.result.filterAll, items.length],
  ];
  const pick = (f: Filter) => {
    setFilter(f);
    setPage(0);
  };
  return (
    <>
      <div className="res-detail-head">
        <div className="res-filters" role="group" aria-label={label}>
          {filters.map(([key, name, n]) => (
            <button key={key} type="button" aria-pressed={filter === key} onClick={() => pick(key)}>
              {name}<span className="res-count">{n}</span>
            </button>
          ))}
        </div>
        {note && <p className="rev-note">{note}</p>}
      </div>
      {rows.length === 0 ? (
        <p className="res-empty">{t.result.noneHere}</p>
      ) : (
        shown.map((i) => <Card key={i.number} item={i} editor={editor?.(i)} />)
      )}
      {pages > 1 && (
        <nav className="res-pager" aria-label={t.result.pages}>
          <button type="button" className="secondary" disabled={page === 0} onClick={() => setPage(page - 1)} aria-label={t.result.prevPage}>‹</button>
          {Array.from({ length: pages }, (_, k) => (
            <button key={k} type="button" aria-current={k === page ? 'page' : undefined} onClick={() => setPage(k)}
              aria-label={t.result.pageOf(k * PAGE + 1, Math.min((k + 1) * PAGE, rows.length))}>
              {k + 1}
            </button>
          ))}
          <button type="button" className="secondary" disabled={page === pages - 1} onClick={() => setPage(page + 1)} aria-label={t.result.nextPage}>›</button>
        </nav>
      )}
    </>
  );
}

function Card({ item, editor }: { item: ReviewItem; editor?: ReactNode }) {
  const { t, formatDate } = useI18n();
  const status = item.correct ? 'right' : item.answer ? 'wrong' : 'blank';
  const given = editor ? t.grade.given : t.review.yourChoice;
  const why = (
    <>
      {item.explanation && (
        <div className="rev-why">
          <div>
            <div className="fb-ailabel"><small>{t.review.why}</small><span className="tag">AI</span></div>
            <p>{item.explanation.correct}</p>
          </div>
          {item.explanation.chosen && (
            <div className="rev-chosen">
              <small>{editor ? t.grade.whyGiven : t.review.whyYours}</small>
              <p>{item.explanation.chosen}</p>
            </div>
          )}
        </div>
      )}
      {item.explanationState === 'pending' && (
        <div className="rev-why" role="status">
          <small>{t.review.pending}</small>
          <i className="rev-skel" />
          <i className="rev-skel is-short" />
        </div>
      )}
    </>
  );
  return (
    <article className="res-card rev-card" id={`rev-q-${item.number}`} tabIndex={-1}>
      <div className="rev-head">
        <strong>{`${t.result.question} ${item.number}`}</strong>
        <span>{item.sectionTitle}</span>
        <span className={`res-badge is-${status}`}>{status === 'right' ? t.result.right : status === 'wrong' ? t.result.wrong : t.result.blankLabel}</span>
      </div>
      {item.prompt && <p className="rev-prompt">{item.prompt}</p>}
      {item.choices ? (
        <ul className="rev-opts">
          {item.choices.map((c) => (
            <li key={c.label + c.text} className={c.mark ? `is-${c.mark}` : undefined}>
              {c.label && <b>{c.label}</b>}
              <span>{c.text}</span>
              {c.mark === 'key' && <em><Icon name="check" size={16} />{t.review.answer}</em>}
              {c.mark === 'wrong' && <em><Icon name="close" size={16} />{given}</em>}
            </li>
          ))}
        </ul>
      ) : (
        <div className="rev-pair">
          <div className={item.correct ? undefined : 'is-wrong'}>
            <small>{given}</small>
            {item.answer ? <span>{item.answer}</span> : <span className="res-blank">{t.result.blank}</span>}
          </div>
          <div className="is-key"><small>{t.review.answer}</small><span>{item.key.join(' / ')}</span></div>
        </div>
      )}
      {editor}
      {!editor && (item.comment || item.cause) && (
        <section className="fb-from" aria-label={item.comment ? t.result.teacherNote : t.review.causeOnly}>
          {item.comment && (
            <>
              <div className="fb-from-head"><strong>{t.result.teacherNote}</strong><span>{formatDate(item.comment.updatedAt)}</span></div>
              <p className="fb-text">{item.comment.text}</p>
            </>
          )}
          {item.cause && <div className="fb-cause">{item.comment ? t.review.cause : t.review.causeOnly} <b>{t.causes[item.cause]}</b></div>}
        </section>
      )}
      {editor && item.explanationState !== 'none' ? (
        <details className="fb-ai">
          <summary>{t.grade.ai}<Icon name="arrow" /></summary>
          {why}
        </details>
      ) : why}
    </article>
  );
}
