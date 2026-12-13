import { useQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { Link, useParams } from 'react-router';
import { ErrorAlert, Icon, Loading, PageHead } from '../../components/ui';
import { examApi, type ReviewItem } from '../../lib/exam-api';
import { useI18n } from '../../lib/i18n';
import { useDateTime } from '../assignments/list';
import '../../styles/result.css';

const PAGE = 10;
type Filter = 'wrong' | 'blank' | 'all';

export function ReviewPage() {
  const { attemptId = '' } = useParams();
  const { t } = useI18n();
  const dateTime = useDateTime();
  const review = useQuery({
    queryKey: ['review', attemptId],
    queryFn: () => examApi.review(attemptId),
    // Poll only while the worker is still writing explanations.
    refetchInterval: (q) => {
      const d = q.state.data;
      return d?.released && d.items.some((i) => i.explanationState === 'pending') ? 5000 : false;
    },
  });
  const [filter, setFilter] = useState<Filter>('wrong');
  const [page, setPage] = useState(0);
  const items = useMemo(() => (review.data?.released ? review.data.items : []), [review.data]);
  const rows = useMemo(
    () => items.filter((i) => filter === 'all' || (filter === 'wrong' ? !i.correct : !i.answer)),
    [items, filter],
  );

  if (review.isPending) return <Loading />;
  if (review.isError) {
    return (
      <>
        <PageHead title={t.review.title} />
        <ErrorAlert error={review.error} />
        <button type="button" className="auto" onClick={() => void review.refetch()}>{t.result.retry}</button>
      </>
    );
  }
  const data = review.data;
  const back = <Link className="button-link auto secondary" to={`/results/${attemptId}`} viewTransition><Icon name="back" />{t.review.back}</Link>;
  if (!data.released) {
    return (
      <>
        <PageHead title={t.review.title} />
        <section className="res-pending">
          <h2>{t.result.submittedTitle}</h2>
          <div className="res-expect">
            <strong>{t.result.expected(dateTime(data.expectedAt))}</strong>
            <span>{t.result.releaseNote}</span>
          </div>
          {back}
        </section>
      </>
    );
  }
  const pages = Math.max(1, Math.ceil(rows.length / PAGE));
  const shown = rows.slice(page * PAGE, page * PAGE + PAGE);
  const correct = items.filter((i) => i.correct).length;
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
    <div className="res rev">
      {back}
      <header className="rev-hero">
        <div>
          <p className="eyebrow">{t.review.title}</p>
          <h1>{data.testTitle}</h1>
        </div>
        <p className="rev-score"><b>{`${correct}/${items.length}`}</b> {t.review.correctWord}</p>
      </header>
      <div className="res-detail-head">
        <div className="res-filters" role="group" aria-label={t.review.title}>
          {filters.map(([key, label, n]) => (
            <button key={key} type="button" aria-pressed={filter === key} onClick={() => pick(key)}>
              {label}<span className="res-count">{n}</span>
            </button>
          ))}
        </div>
        <p className="rev-note">{t.review.aiNote}</p>
      </div>
      {rows.length === 0 ? (
        <p className="res-empty">{t.result.noneHere}</p>
      ) : (
        shown.map((i) => <Card key={i.number} item={i} />)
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
    </div>
  );
}

function Card({ item }: { item: ReviewItem }) {
  const { t } = useI18n();
  const status = item.correct ? 'right' : item.answer ? 'wrong' : 'blank';
  return (
    <article className="res-card rev-card">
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
              {c.mark === 'wrong' && <em><Icon name="close" size={16} />{t.review.yourChoice}</em>}
            </li>
          ))}
        </ul>
      ) : (
        <div className="rev-pair">
          <div className={item.correct ? undefined : 'is-wrong'}>
            <small>{t.review.yourChoice}</small>
            {item.answer ? <span>{item.answer}</span> : <span className="res-blank">{t.result.blank}</span>}
          </div>
          <div className="is-key"><small>{t.review.answer}</small><span>{item.key.join(' / ')}</span></div>
        </div>
      )}
      {item.explanation && (
        <div className="rev-why">
          <div>
            <small>{t.review.why}</small>
            <p>{item.explanation.correct}</p>
          </div>
          {item.explanation.chosen && (
            <div className="rev-chosen">
              <small>{t.review.whyYours}</small>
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
    </article>
  );
}
