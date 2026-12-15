import { useQuery } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { Link, Navigate, useNavigate, useParams } from 'react-router';
import { api, ApiError, type Consents } from '../lib/api';
import { useI18n } from '../lib/i18n';
import { Icon, order, PageHead } from '../components/ui';
import { MOCK_PROJECTS, type Session, type Turn } from '../mocks/student-chatbot';
import './practice.css';

/** Screen 4: the student's own Projects (only the owner sees them) and a create form. FE only: new Projects live until reload. */
export function ChatbotProjectsPage() {
  const { t, lang } = useI18n();
  const nav = useNavigate();
  const [name, setName] = useState('');
  const create = (e: FormEvent) => {
    e.preventDefault();
    const id = `p${Date.now()}`;
    MOCK_PROJECTS.unshift({ id, name: name.trim(), updated: new Date().toLocaleDateString(lang === 'vi' ? 'vi-VN' : 'en-GB'), sources: [], sessions: [] });
    nav(id, { viewTransition: true });
  };
  return (
    <>
      <PageHead eyebrow={t.chatbot.eyebrow} title={t.chatbot.title} lede={t.chatbot.lede} />
      <div className="section-head in" style={order(3)}><h2>{t.chatbot.projects}</h2><span className="tag">{t.student.sample}</span></div>
      <ul className="pr-tiles pr-tiles-3 in" style={order(4)}>
        <li className="pr-tile">
          <form className="cb-new" onSubmit={create}>
            <label htmlFor="cb-name"><strong>{t.chatbot.newTitle}</strong></label>
            <input id="cb-name" required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} placeholder={t.chatbot.newPlaceholder} />
            <button type="submit" disabled={!name.trim()}><Icon name="plus" /> {t.chatbot.create}</button>
          </form>
        </li>
        {MOCK_PROJECTS.map((p) => (
          <li key={p.id} className="pr-tile is-open">
            <strong>{p.name}</strong>
            <span className="muted">{t.chatbot.meta(p.sources.length, p.sessions.length, p.updated)}</span>
            <Link className="button-link" to={p.id} viewTransition>{t.chatbot.open} <Icon name="arrow" /></Link>
          </li>
        ))}
      </ul>
    </>
  );
}

/** Screen 5: sources with checkboxes (sample), chat with the real LLM via /api/chat, chat sessions. */
export function ChatbotProjectPage() {
  const projectId = useParams().projectId;
  // Remount per Project so picked/sessions never carry over between Projects.
  return <ChatbotProject key={projectId} projectId={projectId} />;
}

function ChatbotProject({ projectId }: { projectId?: string }) {
  const { t } = useI18n();
  const project = MOCK_PROJECTS.find((p) => p.id === projectId);
  const [picked, setPicked] = useState<string[]>(() => project?.sources.filter((s) => !s.locked).map((s) => s.id) ?? []);
  const [sessions, setSessions] = useState<Session[]>(() => project?.sessions.length ? project.sessions : [{ id: 'new', title: t.chatbot.newSession, turns: [] }]);
  const [active, setActive] = useState(0);
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState(false);
  const consents = useQuery({ queryKey: ['consents'], queryFn: () => api.get<Consents>('/api/consents') });
  if (!project) return <Navigate to="/chatbot" replace />;

  const session = sessions[active] ?? sessions[0];
  const title = (id: string) => project.sources.find((s) => s.id === id)?.title ?? id;
  const aiOn = consents.data?.current.ai_processing;
  const selected = project.sources.filter((s) => picked.includes(s.id));
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  const addTurns = (at: number, turns: Turn[], title?: string) =>
    setSessions((all) => all.map((s, i) => (i === at ? { ...s, title: s.turns.length || !title ? s.title : title, turns: [...s.turns, ...turns] } : s)));
  const send = async (e: FormEvent) => {
    e.preventDefault();
    const q = draft.trim();
    if (!q || !session || pending) return;
    const at = active;
    const history = [...session.turns, { from: 'me', text: q } as Turn].filter((m) => !m.failed);
    addTurns(at, [{ from: 'me', text: q }], q.slice(0, 40));
    setDraft('');
    setPending(true);
    try {
      // The API takes at most 20 messages of 1000 characters; older turns are dropped.
      const messages = history.slice(-20).map((m) => ({ role: m.from === 'me' ? 'user' : 'assistant', text: m.text.slice(0, 1000) }));
      const res = await api.post<{ reply: string }>('/api/chat', { messages });
      addTurns(at, [{ from: 'ai', text: res.reply }]);
    } catch (err) {
      addTurns(at, [{ from: 'ai', text: err instanceof ApiError && err.status === 429 ? t.chatbot.busy : t.chatbot.failed, failed: true }]);
    } finally {
      setPending(false);
    }
  };
  const newSession = () => { setSessions((all) => [...all, { id: `n${all.length}`, title: t.chatbot.newSession, turns: [] }]); setActive(sessions.length); };

  return (
    <>
      <PageHead eyebrow={t.chatbot.eyebrow} title={project.name} lede={t.chatbot.workLede}>
        <Link className="button-link secondary" to="/chatbot" viewTransition><Icon name="back" /> {t.chatbot.projects}</Link>
      </PageHead>
      <div className="pr-work cb-work in" style={order(3)}>
        <section className="pr-pane cb-sources" aria-labelledby="cb-src">
          <div className="pr-pane-head"><h2 id="cb-src">{t.chatbot.sources}</h2><span className="tag">{t.student.sample}</span></div>
          {project.sources.length ? (
            <ul className="cb-list">
              {project.sources.map((s) => (
                <li key={s.id}>
                  <label className={s.locked ? 'is-locked' : undefined}>
                    <input type="checkbox" checked={picked.includes(s.id)} disabled={s.locked} onChange={() => toggle(s.id)} />
                    <span><span className="cb-title">{s.title}</span><span className="muted pr-small">{t.chatbot.kind[s.kind]}{s.locked && ` · ${t.chatbot.locked}`}</span></span>
                  </label>
                </li>
              ))}
            </ul>
          ) : <p className="muted">{t.chatbot.noSources}</p>}
        </section>
        <section className="pr-pane cb-chat" aria-labelledby="cb-chat">
          <div className="pr-pane-head"><h2 id="cb-chat">{session?.title}</h2><span className="tag tag-live">AI</span></div>
          {consents.isError ? (
            <p className="muted">{t.chatbot.aiDown}</p>
          ) : consents.data && !aiOn ? (
            <div className="pr-agent-off">
              <p>{t.chatbot.aiOff}</p>
              <Link className="button-link secondary" to="/settings" viewTransition>{t.nav.settings}</Link>
            </div>
          ) : (
            <>
              <ul className="pr-msgs" aria-live="polite">
                {!session?.turns.length && <li><span className="pr-who">{t.chatbot.ai}</span>{project.sources.length ? t.chatbot.greet : t.chatbot.noSources}</li>}
                {session?.turns.map((m, i) => (
                  <li key={i} className={m.from === 'me' ? 'cb-me' : undefined}>
                    <span className="pr-who">{m.from === 'me' ? t.chatbot.you : t.chatbot.ai}</span>
                    {m.text}
                    {m.cites?.length ? (
                      <ol className="cb-cites" aria-label={t.chatbot.cites}>
                        {m.cites.map((c) => <li key={c.source + c.where}>{title(c.source)} · {c.where}</li>)}
                      </ol>
                    ) : m.from === 'ai' && !m.failed && <span className="muted pr-small">{t.chatbot.noCites}</span>}
                  </li>
                ))}
                {pending && <li><span className="pr-who">{t.chatbot.ai}</span><span className="muted">{t.chatbot.thinking}</span></li>}
              </ul>
              <form className="cb-ask" onSubmit={send}>
                <label className="sr-only" htmlFor="cb-q">{t.chatbot.ask}</label>
                <input id="cb-q" autoComplete="off" maxLength={1000} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={t.chatbot.ask} disabled={!aiOn || !selected.length} />
                <button type="submit" disabled={!aiOn || !selected.length || !draft.trim() || pending}>{t.chatbot.send}</button>
              </form>
              {!selected.length && project.sources.length > 0 && <p className="muted pr-small">{t.chatbot.pickOne}</p>}
            </>
          )}
        </section>
        <aside className="pr-pane pr-agent" aria-labelledby="cb-ses">
          <div className="pr-pane-head"><h2 id="cb-ses">{t.chatbot.sessions}</h2></div>
          <ul className="cb-list">
            {sessions.map((s, i) => (
              <li key={s.id}><button type="button" className="secondary cb-session" aria-current={i === active} onClick={() => setActive(i)}>{s.title}</button></li>
            ))}
          </ul>
          <button type="button" className="secondary" onClick={newSession}><Icon name="plus" /> {t.chatbot.newSession}</button>
        </aside>
      </div>
    </>
  );
}
