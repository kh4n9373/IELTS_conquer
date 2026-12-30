import { useQuery } from '@tanstack/react-query';
import { Link, useParams, useSearchParams } from 'react-router';
import { ErrorAlert, Icon, Loading, PageHead } from '../../components/ui';
import { examApi, pollExplanations } from '../../lib/exam-api';
import { useI18n } from '../../lib/i18n';
import { useDateTime } from '../assignments/list';
import { ReviewList } from './review-list';

export function ReviewPage() {
  const { attemptId = '' } = useParams();
  const [params] = useSearchParams();
  const { t } = useI18n();
  const dateTime = useDateTime();
  const review = useQuery({
    queryKey: ['review', attemptId],
    queryFn: () => examApi.review(attemptId),
    refetchInterval: (q) => pollExplanations(q.state.data),
  });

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
  const explained = data.items.some((i) => i.explanationState !== 'none');
  const jump = Number(params.get('q'));
  return (
    <div className="res rev">
      {back}
      <header className="rev-hero">
        <div>
          <p className="eyebrow">{t.review.title}</p>
          <h1>{data.testTitle}</h1>
        </div>
        <p className="rev-score"><b>{`${data.items.filter((i) => i.correct).length}/${data.items.length}`}</b> {t.review.correctWord}</p>
      </header>
      <ReviewList key={jump} items={data.items} label={t.review.title} note={explained ? t.review.aiNote : undefined} jump={jump} />
    </div>
  );
}
