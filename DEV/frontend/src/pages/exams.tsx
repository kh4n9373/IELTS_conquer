import { order, PageHead } from '../components/ui';
import { useI18n } from '../lib/i18n';
import { MyAssignmentList } from './assignments/list';
import './practice.css';

/** Screen 9: the tests a teacher assigned. Exam rows (counted) and Practice rows (not) mix, so each row carries its own tag (BR-13). */
export function ExamsPage() {
  const { t } = useI18n();
  return (
    <>
      <PageHead eyebrow={t.exams.eyebrow} title={t.exams.title} lede={t.exams.lede} />
      <p className="ex-rule muted in" style={order(3)}>{t.exams.rule}</p>
      <MyAssignmentList at={4} />
    </>
  );
}
