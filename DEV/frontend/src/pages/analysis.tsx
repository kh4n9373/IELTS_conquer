import { useI18n } from '../lib/i18n';
import { order, PageHead } from '../components/ui';
import { MOCK_QUESTION_TYPES, MOCK_SKILLS, MOCK_TRACKS, MOCK_UNITS, type Attempt } from '../mocks/student-analysis';
import './analysis.css';

const pct = (c: number, t: number) => Math.round((c / t) * 100);
// BR-09 (PRODUCT_SPEC): four confidence levels by the number of questions behind the figure.
export const confidence = (total: number) => (total < 5 ? 'none' : total < 10 ? 'low' : total < 20 ? 'mid' : 'high');

function TrendTile({ name, attempts }: { name: string; attempts: Attempt[] }) {
  const { t } = useI18n();
  const n = attempts.length;
  const enough = n >= 3; // BR-08
  const x = (i: number) => 20 + (i * 260) / Math.max(n - 1, 1);
  const y = (band: number) => 110 - ((band - 4) / 5) * 100; // band 4..9
  const delta = (attempts.at(-1)?.band ?? 0) - (attempts[0]?.band ?? 0);
  return (
    <section className="an-tile" aria-label={name}>
      <h3>{name}</h3>
      <svg className="an-trend" viewBox="0 0 300 120" role="img" aria-label={attempts.map((a) => `${a.label} ${a.band}`).join(', ')}>
        {[5, 6, 7, 8].map((b) => <line key={b} x1="0" x2="300" y1={y(b)} y2={y(b)} className="an-grid-line" />)}
        {enough && <polyline points={attempts.map((a, i) => `${x(i)},${y(a.band)}`).join(' ')} className="an-line" />}
        {attempts.map((a, i) => <circle key={a.label} cx={x(i)} cy={y(a.band)} r="5" className="an-dot" />)}
      </svg>
      <ol className="an-attempts">
        {attempts.map((a) => (
          <li key={a.label}>
            <span>{a.label}</span>
            <strong>{a.band.toFixed(1)}</strong>
            <span className="muted">{t.analysis.correct(a.correct, a.total)}</span>
          </li>
        ))}
      </ol>
      <p className="an-verdict">
        {!enough ? t.analysis.notEnough(n)
          : delta > 0 ? t.analysis.trendUp(delta.toFixed(1), n)
          : delta < 0 ? t.analysis.trendDown((-delta).toFixed(1), n)
          : t.analysis.trendFlat(n)}
      </p>
    </section>
  );
}

function SkillRadar() {
  const { t } = useI18n();
  // Axes: up, right, down, left. A skill without data gets no point, so it is never drawn as 0 (PRG-01).
  const dirs = MOCK_SKILLS.map((_, i) => [Math.round(Math.sin((i * Math.PI) / 2)), -Math.round(Math.cos((i * Math.PI) / 2))] as const);
  const points = MOCK_SKILLS.map((s, i) => {
    const r = 80 * (s.correct / s.total);
    return s.total ? [100 + (dirs[i]?.[0] ?? 0) * r, 100 + (dirs[i]?.[1] ?? 0) * r] : null;
  });
  const drawn = points.filter((p) => p !== null);
  return (
    <section className="an-tile" aria-labelledby="an-skills">
      <h3 id="an-skills">{t.analysis.skills}</h3>
      <p className="muted">{t.analysis.skillsNote}</p>
      <div className="an-radar-wrap">
        <svg className="an-radar" viewBox="0 0 200 200" aria-hidden="true">
          {[0.5, 1].map((r) => <polygon key={r} points={dirs.map(([dx, dy]) => `${100 + dx * 80 * r},${100 + dy * 80 * r}`).join(' ')} className="an-grid-line" />)}
          {dirs.map(([dx, dy], i) => <line key={i} x1="100" y1="100" x2={100 + dx * 80} y2={100 + dy * 80} className={MOCK_SKILLS[i]?.total ? 'an-grid-line' : 'an-axis-empty'} />)}
          {drawn.length >= 3 && <polygon points={drawn.map((p) => p.join(',')).join(' ')} className="an-area" />}
          {drawn.map((p) => <circle key={p.join()} cx={p[0]} cy={p[1]} r="5" className="an-dot" />)}
        </svg>
        <ul className="an-skill-list">
          {MOCK_SKILLS.map((s) => (
            <li key={s.skill}>
              <span>{t.analysis.skillNames[s.skill]}</span>
              {s.total ? (
                <>
                  <strong>{pct(s.correct, s.total)}%</strong>
                  <span className="muted">{t.analysis.correct(s.correct, s.total)} · {t.analysis.confidence[confidence(s.total)]}</span>
                </>
              ) : <span className="tag tag-pending">{t.analysis.noData}</span>}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

export function AnalysisPage() {
  const { t } = useI18n();
  return (
    <>
      <PageHead eyebrow={t.analysis.eyebrow} title={t.analysis.title} lede={t.analysis.lede} />
      <div className="an in" style={order(3)}>
        <div className="section-head">
          <h2>{t.analysis.trend}</h2>
          <span className="tag">{t.student.sample}</span>
        </div>
        <p className="muted an-note">{t.analysis.separate}</p>
        <div className="an-grid">
          {MOCK_TRACKS.map((track) => <TrendTile key={track.key} name={t.analysis.tracks[track.key]} attempts={track.attempts} />)}
          <SkillRadar />
          <section className="an-tile" aria-labelledby="an-types">
            <h3 id="an-types">{t.analysis.types}</h3>
            <ul className="an-bars">
              {MOCK_QUESTION_TYPES.map((q) => (
                <li key={q.type}>
                  <span>{q.type}</span>
                  <strong>{pct(q.correct, q.total)}%</strong>
                  <span className="an-bar" aria-hidden="true"><i style={{ width: `${pct(q.correct, q.total)}%` }} /></span>
                  <span className="muted">{t.analysis.correct(q.correct, q.total)} · {t.analysis.confidence[confidence(q.total)]}</span>
                </li>
              ))}
            </ul>
          </section>
          <section className="an-tile an-wide" aria-labelledby="an-units">
            <h3 id="an-units">{t.analysis.units}</h3>
            <p className="muted">{t.analysis.unitsNote}</p>
            <ul className="an-units">
              {MOCK_UNITS.map((u) => (
                <li key={u.unit}>
                  <strong>{u.unit}</strong>
                  <span className="an-bar" aria-hidden="true"><i style={{ width: `${(u.done / u.tests) * 100}%` }} /></span>
                  <span>{t.analysis.unitProgress(u.done, u.tests)}</span>
                  {u.total ? (
                    <span className="muted">{pct(u.correct, u.total)}% · {t.analysis.correct(u.correct, u.total)} · {t.analysis.confidence[confidence(u.total)]}</span>
                  ) : <span className="muted">{t.analysis.unitEmpty}</span>}
                </li>
              ))}
            </ul>
          </section>
        </div>
      </div>
    </>
  );
}
