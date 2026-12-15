import { useState } from 'react';
import { order, PageHead } from '../components/ui';
import { useI18n } from '../lib/i18n';
import { MOCK_REVISION, MOCK_SELF_TESTS } from '../mocks/student-exams';
import { MyAssignmentList } from './assignments/list';
import { confidence } from './analysis';
import './assignments/assignments.css';
import './practice.css';

const TABS = ['assigned', 'self', 'revision'] as const;
type Tab = (typeof TABS)[number];

/** Screen 9: three tabs; each says whether its work counts toward main progress (BR-13: exam and practice stay apart). */
export function ExamsPage() {
  const { t } = useI18n();
  const [tab, setTab] = useState<Tab>('assigned');
  const sample = <span className="tag">{t.student.sample}</span>;
  // shortcut: no self-practice or revision attempt API yet, so these rows show "Sắp có" instead of opening a fake flow (section 7).
  const soon = <span className="tag tag-pending">{t.common.soon}</span>;
  return (
    <>
      <PageHead eyebrow={t.exams.eyebrow} title={t.exams.title} lede={t.exams.lede} />
      <div className="seg ex-tabs in" role="tablist" aria-label={t.exams.title} style={order(3)}>
        {TABS.map((k) => (
          <button key={k} type="button" role="tab" className="secondary" aria-selected={tab === k} onClick={() => setTab(k)}>{t.exams.tabs[k]}</button>
        ))}
      </div>
      <p className="ex-rule in" style={order(4)}>
        {/* Assigned mixes Exam rows (counted) and Practice rows (not), so each row carries its own tag (BR-13). */}
        {tab !== 'assigned' && <span className="tag">{t.exams.notCounts}</span>}
        <span className="muted">{t.exams.rule[tab]}</span>
        {tab !== 'assigned' && sample}
      </p>
      <div role="tabpanel" aria-label={t.exams.tabs[tab]}>
        {tab === 'assigned' && <MyAssignmentList at={5} />}
        {tab === 'self' && (
          <ul className="pr-tiles pr-tiles-3 in" style={order(5)}>
            {MOCK_SELF_TESTS.map((x) => (
              <li key={x.id} className="pr-tile is-open">
                <strong>{x.title}</strong>
                <span className="muted">{t.exams.kind[x.kind]} · {t.exams.size(x.questions, x.minutes)}</span>
                {soon}
              </li>
            ))}
          </ul>
        )}
        {tab === 'revision' && (
          <ul className="pr-tiles pr-tiles-3 in" style={order(5)}>
            {MOCK_REVISION.map((x) => (
              <li key={x.id} className="pr-tile is-open">
                <strong>{t.exams.wrong(x.wrong)}</strong>
                <span className="muted">{x.source} · {t.analysis.correct(x.correct, x.total)} · {t.analysis.confidence[confidence(x.total)]}</span>
                <span className="muted">{x.types.join(' · ')}</span>
                {soon}
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  );
}
