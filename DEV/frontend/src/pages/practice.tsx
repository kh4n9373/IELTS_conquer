import { useQuery } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { Link, Navigate, useParams } from 'react-router';
import { api, type Consents } from '../lib/api';
import { useI18n } from '../lib/i18n';
import { Icon, order, PageHead } from '../components/ui';
import { MOCK_PASSAGE, MOCK_QUESTIONS, MOCK_TYPES, type PracticeType } from '../mocks/student-practice';
import { confidence } from './analysis';
import './practice.css';

const SKILLS = ['reading', 'listening', 'writing', 'speaking'] as const;
const norm = (s: string) => s.trim().toLowerCase().replace(/\s+/g, ' ');

function Sample() {
  const { t } = useI18n();
  return <span className="tag">{t.student.sample}</span>;
}

/** Screen 6: four skills, only Reading opens; the others show their place but lead nowhere (section 7, "Sắp có"). */
export function PracticeSkillsPage() {
  const { t } = useI18n();
  return (
    <>
      <PageHead eyebrow={t.practice.eyebrow} title={t.practice.skillsTitle} lede={t.practice.skillsLede} />
      <ul className="pr-tiles pr-tiles-4 in" style={order(3)}>
        {SKILLS.map((s) => (
          <li key={s} className={s === 'reading' ? 'pr-tile is-open' : 'pr-tile'}>
            <strong>{t.analysis.skillNames[s]}</strong>
            <span className="muted">{t.practice.skillBody[s]}</span>
            {s === 'reading'
              ? <Link className="button-link" to="reading" viewTransition>{t.practice.open} <Icon name="arrow" /></Link>
              : <span className="tag tag-pending">{t.common.soon}</span>}
          </li>
        ))}
      </ul>
    </>
  );
}

/** Screen 7: BR-18 question-type groups for Reading. */
export function PracticeTypesPage() {
  const { t } = useI18n();
  if (useParams().skill !== 'reading') return <Navigate to="/practice" replace />;
  return (
    <>
      <PageHead eyebrow={t.practice.eyebrow} title={t.practice.typesTitle} lede={t.practice.typesLede}>
        <Link className="button-link secondary" to="/practice" viewTransition><Icon name="back" /> {t.practice.skillsTitle}</Link>
      </PageHead>
      <div className="section-head in" style={order(3)}><h2>Reading</h2><Sample /></div>
      <ul className="pr-tiles in" style={order(4)}>
        {MOCK_TYPES.map((ty) => (
          <li key={ty.key} className="pr-tile is-open">
            <strong>{ty.name}</strong>
            <span className="muted">{ty.forms.join(' · ')}</span>
            <span className="muted">{t.practice.size(ty.questions, ty.minutes)}</span>
            <Link className="button-link" to={ty.key} viewTransition>{t.practice.start} <Icon name="arrow" /></Link>
          </li>
        ))}
      </ul>
    </>
  );
}

type Msg = { id: number; text: string };

/** Screen 8: passage and questions in the middle, the skill agent on the right. Agent hints before, explains only after Check (SF-11). */
export function PracticeDoPage() {
  const { t } = useI18n();
  const { skill, type } = useParams();
  const set = MOCK_QUESTIONS[type as PracticeType];
  const meta = MOCK_TYPES.find((m) => m.key === type);
  const [answers, setAnswers] = useState<Record<number, string>>({});
  const [checked, setChecked] = useState(false);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const consents = useQuery({ queryKey: ['consents'], queryFn: () => api.get<Consents>('/api/consents') });
  if (skill !== 'reading' || !set || !meta) return <Navigate to="/practice/reading" replace />;

  const isRight = (n: number) => set.questions.find((q) => q.n === n)?.answer.some((a) => norm(a) === norm(answers[n] ?? '')) ?? false;
  const correct = set.questions.filter((q) => isRight(q.n)).length;
  const total = set.questions.length;
  const say = (text: string) => setMsgs((m) => [...m, { id: m.length, text }]);
  const hint = () => {
    const q = set.questions.find((x) => !answers[x.n]?.trim()) ?? set.questions[0];
    if (q) say(`${t.practice.hintFor(q.n)} ${q.hint}`);
  };
  const explain = () => {
    const wrong = set.questions.filter((q) => !isRight(q.n));
    if (!wrong.length) say(t.practice.allRight);
    wrong.forEach((q) => say(`${t.practice.whyFor(q.n, q.answer[0] ?? '')} ${q.why}`));
  };
  const check = (e: FormEvent) => { e.preventDefault(); setChecked(true); };
  const reset = () => { setAnswers({}); setChecked(false); setMsgs([]); };
  const aiOn = consents.data?.current.ai_processing;

  return (
    <>
      <PageHead eyebrow={`${t.practice.eyebrow} · Reading`} title={meta.name} lede={set.instruction}>
        <Link className="button-link secondary" to="/practice/reading" viewTransition><Icon name="back" /> {t.practice.typesTitle}</Link>
      </PageHead>
      <div className="pr-work in" style={order(3)}>
        <article className="pr-pane pr-passage" aria-labelledby="pr-passage">
          <div className="pr-pane-head"><h2 id="pr-passage">{MOCK_PASSAGE.title}</h2><Sample /></div>
          {MOCK_PASSAGE.paragraphs.map((p) => <p key={p}>{p}</p>)}
        </article>
        <form className="pr-pane pr-questions" onSubmit={check} aria-labelledby="pr-q">
          <div className="pr-pane-head"><h2 id="pr-q">{t.practice.questions(total)}</h2></div>
          <ol className="pr-qlist">
            {set.questions.map((q) => {
              const state = checked ? (isRight(q.n) ? 'is-right' : 'is-wrong') : '';
              const id = `pr-a${q.n}`;
              return (
                <li key={q.n} className={state}>
                  <label htmlFor={id}><b>{q.n}.</b> {q.prompt}</label>
                  {q.options ? (
                    <select id={id} value={answers[q.n] ?? ''} disabled={checked} onChange={(e) => setAnswers({ ...answers, [q.n]: e.target.value })}>
                      <option value="">{t.practice.choose}</option>
                      {q.options.map((o) => <option key={o} value={o}>{o}</option>)}
                    </select>
                  ) : (
                    <input id={id} type="text" autoComplete="off" value={answers[q.n] ?? ''} disabled={checked} onChange={(e) => setAnswers({ ...answers, [q.n]: e.target.value })} />
                  )}
                  {checked && <span className="pr-mark">{isRight(q.n) ? t.practice.right : t.practice.wrong(q.answer[0] ?? '')}</span>}
                </li>
              );
            })}
          </ol>
          <div className="pr-actions">
            {checked ? (
              <>
                <p className="pr-score"><strong>{t.analysis.correct(correct, total)}</strong> <span className="muted">· {t.analysis.confidence[confidence(total)]}</span></p>
                <button type="button" className="secondary" onClick={reset}>{t.practice.again}</button>
              </>
            ) : <button type="submit"><Icon name="check" /> {t.practice.check}</button>}
          </div>
        </form>
        <aside className="pr-pane pr-agent" aria-labelledby="pr-agent">
          <div className="pr-pane-head"><h2 id="pr-agent">{t.practice.agent}</h2><span className="tag tag-live">AI</span></div>
          {consents.isError ? (
            <p className="muted">{t.practice.aiDown}</p>
          ) : consents.data && !aiOn ? (
            <div className="pr-agent-off">
              <p>{t.practice.aiOff}</p>
              <Link className="button-link secondary" to="/settings" viewTransition>{t.nav.settings}</Link>
            </div>
          ) : (
            <>
              <ul className="pr-msgs" aria-live="polite">
                <li><span className="pr-who">{t.practice.canned}</span>{t.practice.greet}</li>
                {msgs.map((m) => <li key={m.id}><span className="pr-who">{t.practice.canned}</span>{m.text}</li>)}
              </ul>
              <div className="pr-agent-actions">
                <button type="button" className="secondary" onClick={hint} disabled={!aiOn}>{t.practice.hint}</button>
                <button type="button" className="secondary" onClick={explain} disabled={!aiOn || !checked} title={checked ? undefined : t.practice.explainLocked}>{t.practice.explain}</button>
              </div>
              {!checked && <p className="muted pr-small">{t.practice.explainLocked}</p>}
            </>
          )}
        </aside>
      </div>
    </>
  );
}
