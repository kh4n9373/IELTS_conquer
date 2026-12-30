import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router';
import { api, type ClassSummary, type Consents } from '../lib/api';
import { useI18n } from '../lib/i18n';
import { useFreshItems } from '../lib/motion';
import type { Copy } from '../locales/vi';
import { useChatConfig, useMe } from '../app/session';
import { MOCK_LATEST_ASSIGNMENT, MOCK_TODAY } from '../mocks/student-home';
import { Empty, ErrorAlert, Icon, Loading, order, PageHead, type IconName } from '../components/ui';

/** The four student areas. Each route shows SoonPage until its real page replaces it in main.tsx. */
export const AREAS: [keyof Copy['student']['areas'], string, IconName][] = [
  ['chatbot', '/chatbot', 'chat'],
  ['practice', '/practice', 'pen'],
  ['exam', '/exams', 'exam'],
  ['analysis', '/analysis', 'chart'],
];

function SampleTag() {
  const { t } = useI18n();
  return <span className="tag">{t.student.sample}</span>;
}

export function StudentHomePage() {
  const me = useMe();
  const { t, lang } = useI18n();
  const chatOpen = !!useChatConfig().data?.chatEnabled;
  const classes = useQuery({ queryKey: ['classes'], queryFn: () => api.get<ClassSummary[]>('/api/classes') });
  const listRef = useFreshItems<HTMLUListElement>(classes.data?.map((c) => c.id).join() ?? '');
  const due = new Date(MOCK_LATEST_ASSIGNMENT.due).toLocaleDateString(lang === 'vi' ? 'vi-VN' : 'en-GB');
  return (
    <>
      <PageHead eyebrow={me.data ? t.student.hello(me.data.displayName) : undefined} title={t.student.title} lede={t.student.lede} />
      <section className="in" style={order(3)} aria-labelledby="today-title">
        <div className="section-head">
          <h2 id="today-title">{t.student.today}</h2>
          <SampleTag />
        </div>
        <ul className="soon-list">
          {MOCK_TODAY.map((task) => (
            <li key={task.title}>
              <span className="muted">{t.student.taskKind[task.kind]}</span>
              <strong>{task.title}</strong>
              <span className="muted">{t.student.minutes(task.minutes)}</span>
            </li>
          ))}
          <li>
            <span className="muted">{t.student.latest}</span>
            <strong>{MOCK_LATEST_ASSIGNMENT.title}</strong>
            <span className="muted">{MOCK_LATEST_ASSIGNMENT.className} · {t.student.due(due)}</span>
            <Link to="/assignments" viewTransition>{t.nav.myWork}</Link>
          </li>
          <li>
            <span className="muted">{t.student.streak}</span>
            <strong>—</strong>
            <span className="tag">{t.common.soon}</span>
          </li>
        </ul>
      </section>
      <section className="soon in" style={order(4)} aria-labelledby="areas-title">
        <div className="section-head"><h2 id="areas-title">{t.student.areasTitle}</h2></div>
        <ul className="soon-list">
          {AREAS.filter(([key]) => key !== 'chatbot' || chatOpen).map(([key, to, icon]) => (
            <li key={key}>
              <Icon name={icon} size={22} />
              <Link to={to} viewTransition><strong>{t.student.areas[key].title}</strong></Link>
              <span className="muted">{t.student.areas[key].body}</span>
            </li>
          ))}
        </ul>
      </section>
      <section className="covers-wrap in" style={order(5)}>
        <div className="section-head"><h2>{t.student.yourClasses}</h2></div>
        <ErrorAlert error={classes.error} />
        {classes.isPending && <Loading />}
        {classes.data?.length === 0 && <Empty title={t.student.noClassTitle}>{t.student.noClassBody}</Empty>}
        <ul className="covers" ref={listRef}>
          {classes.data?.map((c) => (
            <li key={c.id} data-key={c.id} className={`cover${c.status === 'archived' ? ' is-archived' : ''}`}>
              <span className="cover-label" aria-hidden="true">IELTS · Reading</span>
              <span className="cover-name">{c.name}</span>
              {c.status === 'archived' && <span className="tag">{t.common.archived}</span>}
            </li>
          ))}
        </ul>
      </section>
    </>
  );
}

/** Placeholder for an area without a screen yet: shows where it is and what it is for, no fake flow. */
export function SoonPage({ area }: { area: keyof Copy['student']['areas'] }) {
  const { t } = useI18n();
  return (
    <PageHead eyebrow={t.common.soon} title={t.student.areas[area].title} lede={t.student.areas[area].body}>
      <Link className="button-link secondary" to="/home" viewTransition>{t.nav.home}</Link>
    </PageHead>
  );
}

export function SettingsPage() {
  const { t } = useI18n();
  const client = useQueryClient();
  const consents = useQuery({ queryKey: ['consents'], queryFn: () => api.get<Consents>('/api/consents') });
  const update = useMutation({
    mutationFn: (body: { purpose: 'core_learning' | 'ai_processing'; granted: boolean }) => api.post('/api/consents', body),
    onSuccess: () => client.invalidateQueries({ queryKey: ['consents'] }),
  });
  return (
    <>
      <PageHead eyebrow={t.settings.eyebrow} title={t.settings.title} lede={t.settings.lede} />
      <section className="consent in" style={order(3)}>
        <div className="section-head"><h2>{t.settings.consent}</h2></div>
        <div className="stack">
          <ErrorAlert error={consents.error ?? update.error} />
          {consents.isPending && <Loading />}
          {consents.data && (
            <>
              <p className="muted">{t.consent.terms} {t.settings.version} {consents.data.termsVersion}</p>
              <label className={`switch-row${consents.data.current.ai_processing ? ' is-on' : ''}`}>
                <span className="switch-copy">
                  <span className="switch-state">{consents.data.current.ai_processing ? t.settings.on : t.settings.off}</span>
                  <span>{t.consent.ai}</span>
                </span>
                <span className="switch">
                  <input
                    type="checkbox"
                    role="switch"
                    checked={consents.data.current.ai_processing}
                    disabled={update.isPending}
                    onChange={(e) => update.mutate({ purpose: 'ai_processing', granted: e.target.checked })}
                  />
                  <span className="switch-track" aria-hidden="true"><span className="switch-thumb" /></span>
                </span>
              </label>
            </>
          )}
        </div>
      </section>
    </>
  );
}
