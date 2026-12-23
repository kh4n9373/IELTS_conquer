import { useQuery } from '@tanstack/react-query';
import { createElement, Fragment, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { Link, Navigate, useNavigate, useParams } from 'react-router';
import { api, ApiError, type Consents } from '../lib/api';
import { clip } from '../lib/clip';
import { useI18n } from '../lib/i18n';
import { parseMarkdown, type Run } from '../lib/markdown';
import { Icon, order, PageHead } from '../components/ui';
import { MOCK_PROJECTS, type Cite, type Session, type SourceKind, type Turn } from '../mocks/student-chatbot';
import './practice.css';

const KINDS: SourceKind[] = ['teacher', 'own', 'submitted'];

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
      <PageHead eyebrow={t.chatbot.eyebrow} title={t.chatbot.title} lede={t.chatbot.lede}>
        <ul className="cb-legend">
          {KINDS.map((k) => <li key={k}><span className={`cb-k cb-k-${k}`} aria-hidden="true" />{t.chatbot.kind[k]}</li>)}
          <li><span className="cb-sample">{t.student.sample}</span></li>
        </ul>
      </PageHead>
      <ul className="cb-grid in" style={order(4)}>
        <li className="cb-new">
          <form onSubmit={create}>
            <label htmlFor="cb-name">{t.chatbot.newTitle}</label>
            <p>{t.chatbot.newBody}</p>
            <input id="cb-name" required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} placeholder={t.chatbot.newPlaceholder} />
            <button type="submit" disabled={!name.trim()}><Icon name="plus" /> {t.chatbot.create}</button>
          </form>
        </li>
        {MOCK_PROJECTS.map((p) => {
          const asked = p.sessions.find((s) => s.turns.length);
          return (
            <li key={p.id}>
              <Link className="cb-tile" to={p.id} viewTransition>
                <span className="cb-tile-top">
                  <span className="cb-bar" aria-hidden="true">
                    {p.sources.length ? p.sources.map((s) => <span key={s.id} className={`cb-k-${s.kind}`} />) : <span />}
                  </span>
                  <strong>{t.chatbot.srcCount(p.sources.length)}</strong>
                </span>
                <h2>{p.name}</h2>
                <p>{asked ? t.chatbot.last(asked.title) : t.chatbot.notAsked}</p>
                <span className="cb-tile-foot">
                  <span><strong>{t.chatbot.sesCount(p.sessions.length)}</strong> · {t.chatbot.edited(p.updated)}</span>
                  <span className="cb-go" aria-hidden="true"><Icon name="arrow" size={16} /></span>
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </>
  );
}

/** Screen 5: sources (sample), chat with the real LLM via /api/chat, sessions and a citation pane (sample). */
export function ChatbotProjectPage() {
  const projectId = useParams().projectId;
  // Remount per Project so picked/sessions never carry over between Projects.
  return <ChatbotProject key={projectId} projectId={projectId} />;
}

/** Bold, lists and line breaks from model output, rendered as React text (never as HTML). */
function Markdown({ text }: { text: string }) {
  const line = (l: Run[]) => l.map((r, i) => (r.bold ? <strong key={i}>{r.text}</strong> : r.text));
  return (
    <div className="cb-md">
      {parseMarkdown(text).map((b, i) => b.type === 'p'
        ? <p key={i}>{b.lines.map((l, j) => <Fragment key={j}>{j > 0 && <br />}{line(l)}</Fragment>)}</p>
        : createElement(b.type, { key: i, start: b.start }, b.lines.map((l, j) => <li key={j}>{line(l)}</li>)))}
    </div>
  );
}

type Tab = 'sources' | 'chat' | 'cites';

function ChatbotProject({ projectId }: { projectId?: string }) {
  const { t } = useI18n();
  const project = MOCK_PROJECTS.find((p) => p.id === projectId);
  const [picked, setPicked] = useState<string[]>(() => project?.sources.filter((s) => !s.locked).map((s) => s.id) ?? []);
  const [sessions, setSessions] = useState<Session[]>(() => project?.sessions.length ? project.sessions : [{ id: 'new', title: t.chatbot.newSession, turns: [] }]);
  const [active, setActive] = useState(0);
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState(false);
  // Mobile only: which of the three panes shows. Desktop shows all three.
  const [tab, setTab] = useState<Tab>('chat');
  const [cite, setCite] = useState<{ c: Cite; n: number } | undefined>(() => {
    const c = project?.sessions.flatMap((s) => s.turns).find((m) => m.cites?.length)?.cites?.[0];
    return c && { c, n: 1 };
  });
  const consents = useQuery({ queryKey: ['consents'], queryFn: () => api.get<Consents>('/api/consents') });
  const msgs = useRef<HTMLDivElement>(null);
  const session = sessions[active] ?? sessions[0];
  useEffect(() => { msgs.current?.scrollTo({ top: msgs.current.scrollHeight }); }, [session?.turns.length, pending]);
  if (!project) return <Navigate to="/chatbot" replace />;

  const aiOn = consents.data?.current.ai_processing;
  const on = (id: Tab) => (tab === id ? ' is-on' : '');
  const citeSrc = cite && project.sources.find((s) => s.id === cite.c.source);
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  const addTurns = (at: number, turns: Turn[], title?: string) =>
    setSessions((all) => all.map((s, i) => (i === at ? { ...s, title: s.turns.length || !title ? s.title : title, turns: [...s.turns, ...turns] } : s)));
  const send = async (e: FormEvent) => {
    e.preventDefault();
    const q = draft.trim();
    if (!q || !session || pending) return;
    const at = active;
    const history = [...session.turns, { from: 'me', text: q } as Turn].filter((m) => !m.failed);
    addTurns(at, [{ from: 'me', text: q }], clip(q, 40));
    setDraft('');
    setPending(true);
    try {
      // The API takes at most 20 messages of 1000 characters; older turns are dropped.
      const messages = history.slice(-20).map((m) => ({ role: m.from === 'me' ? 'user' : 'assistant', text: clip(m.text, 1000) }));
      const res = await api.post<{ reply: string }>('/api/chat', { messages });
      addTurns(at, [{ from: 'ai', text: res.reply }]);
    } catch (err) {
      const text = !(err instanceof ApiError) ? t.chatbot.failed : err.code === 'exam_in_progress' ? t.chatbot.examInProgress : err.status === 429 ? t.chatbot.busy : t.chatbot.failed;
      addTurns(at, [{ from: 'ai', text, failed: true }]);
    } finally {
      setPending(false);
    }
  };
  // Enter sends, Shift+Enter breaks the line; never while an IME (Vietnamese Telex) is composing.
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); e.currentTarget.form?.requestSubmit(); }
  };
  const newSession = () => { setSessions((all) => [...all, { id: `n${all.length}`, title: t.chatbot.newSession, turns: [] }]); setActive(sessions.length); setTab('chat'); };

  return (
    <div className="cb-ws in" style={order(1)}>
      <div className="cb-ws-head">
        <Link className="cb-back" to="/chatbot" viewTransition><Icon name="back" size={16} /> {t.chatbot.back}</Link>
        <h1>{project.name}</h1>
        <span className="cb-sample">{t.student.sample}</span>
      </div>
      <div role="tablist" aria-label={t.chatbot.tabsLabel} className="cb-tabs">
        {(['sources', 'chat', 'cites'] as const).map((id) => (
          <button key={id} type="button" role="tab" aria-selected={tab === id} aria-controls={`cb-pane-${id}`} onClick={() => setTab(id)}>
            {t.chatbot.tabs[id]}{id === 'sources' && project.sources.length > 0 && ` ${picked.length}/${project.sources.length}`}
          </button>
        ))}
      </div>
      <div className="cb-work">
        <aside id="cb-pane-sources" className={`cb-side${on('sources')}`} aria-label={`${t.chatbot.sources} · ${t.chatbot.sessions}`}>
          <div className="cb-side-head">
            <h2>{t.chatbot.sources} <span>{project.sources.length ? t.chatbot.srcOn(picked.length, project.sources.length) : 0}</span></h2>
          </div>
          {project.sources.length ? (
            <ul className="cb-srcs">
              {project.sources.map((s) => (
                <li key={s.id}>
                  <label className={s.locked ? 'is-locked' : undefined}>
                    {s.locked && <Icon name="lock" />}
                    <input type="checkbox" className={s.locked ? 'sr-only' : undefined} checked={picked.includes(s.id)} disabled={s.locked} onChange={() => toggle(s.id)} />
                    <span>
                      <span className="cb-title">{s.title}</span>
                      <span className="cb-src-kind">{!s.locked && <span className={`cb-k cb-k-${s.kind}`} aria-hidden="true" />}{s.locked ? t.chatbot.locked : t.chatbot.kind[s.kind]}</span>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          ) : <p className="cb-side-note">{t.chatbot.srcEmpty}</p>}
          <div className="cb-side-head">
            <h2>{t.chatbot.sessions}</h2>
            <button type="button" className="cb-new-ses" onClick={newSession}><Icon name="plus" size={14} /> {t.chatbot.newSession}</button>
          </div>
          <ul className="cb-sessions">
            {sessions.map((s, i) => (
              <li key={s.id}>
                <button type="button" aria-current={i === active} onClick={() => { setActive(i); setTab('chat'); }}>
                  <span>{s.title}</span>
                  <span className="cb-ses-meta">{s.turns.length ? t.chatbot.turnCount(s.turns.length) : t.chatbot.noTurns}</span>
                </button>
              </li>
            ))}
          </ul>
          <p className="cb-private"><Icon name="lock" size={14} /> {t.chatbot.privateNote}</p>
        </aside>

        <section id="cb-pane-chat" className={`cb-chat${on('chat')}`} aria-labelledby="cb-chat-title">
          <div className="cb-pane-head"><h2 id="cb-chat-title">{session?.title}</h2><span className="tag tag-live">AI</span></div>
          {consents.isError ? (
            <p className="cb-state" role="status">{t.chatbot.aiDown}</p>
          ) : consents.data && !aiOn ? (
            <div className="cb-state" role="status">
              <h3>{t.chatbot.aiOffTitle}</h3>
              <p>{t.chatbot.aiOff}</p>
              <Link className="button-link cb-cta" to="/settings" viewTransition>{t.nav.settings} <Icon name="arrow" /></Link>
            </div>
          ) : (
            <>
              <div className="cb-msgs" ref={msgs} aria-live="polite">
                {!session?.turns.length && (project.sources.length ? (
                  <div className="cb-ai"><span className="cb-who">{t.chatbot.ai}</span><p>{t.chatbot.greet}</p></div>
                ) : (
                  <div className="cb-empty">
                    <span className="cb-rule" aria-hidden="true" />
                    <h3>{t.chatbot.emptyTitle}</h3>
                    <p>{t.chatbot.emptyBody}</p>
                    <h4>{t.chatbot.addFrom}</h4>
                    <ul>
                      {(['own', 'teacher', 'submitted'] as const).map((k) => (
                        <li key={k}><strong><span className={`cb-k cb-k-${k}`} aria-hidden="true" />{t.chatbot.add[k][0]}</strong><span>{t.chatbot.add[k][1]}</span></li>
                      ))}
                    </ul>
                  </div>
                ))}
                {session?.turns.map((m, i) => m.from === 'me' ? (
                  <div key={i} className="cb-me"><span className="sr-only">{t.chatbot.you}: </span>{m.text}</div>
                ) : m.failed ? (
                  <p key={i} className="cb-failed" role="alert">{m.text}</p>
                ) : (
                  <div key={i} className="cb-ai">
                    <span className="cb-who">{m.sample ? t.chatbot.aiSample : t.chatbot.ai}</span>
                    <Markdown text={m.text} />
                    {m.cites?.length ? (
                      <ol className="cb-cites" aria-label={t.chatbot.cites}>
                        {m.cites.map((c, j) => (
                          <li key={c.label}>
                            <button type="button" aria-pressed={cite?.c === c} onClick={() => { setCite({ c, n: j + 1 }); setTab('cites'); }}>
                              <strong>{j + 1}</strong>{c.label}
                            </button>
                          </li>
                        ))}
                      </ol>
                    ) : null}
                  </div>
                ))}
                {pending && <div className="cb-ai"><span className="cb-who">{t.chatbot.ai}</span><p className="muted">{t.chatbot.thinking}</p></div>}
              </div>
              <form className="cb-composer" onSubmit={send}>
                {!session?.turns.length && (
                  <div className="cb-chips">
                    {t.chatbot.chips.map((q) => <button key={q} type="button" disabled={!aiOn} onClick={() => setDraft(q)}>{q}</button>)}
                  </div>
                )}
                <div className="cb-ask-box">
                  <label className="sr-only" htmlFor="cb-q">{t.chatbot.ask}</label>
                  <textarea id="cb-q" rows={2} maxLength={1000} value={draft} onChange={(e) => setDraft(e.target.value)} onKeyDown={onKey} placeholder={t.chatbot.askPlaceholder} disabled={!aiOn} aria-describedby="cb-q-hint" />
                  <button type="submit" disabled={!aiOn || !draft.trim() || pending}>{t.chatbot.send} <Icon name="arrow" size={16} /></button>
                </div>
                <p id="cb-q-hint" className="cb-hint">{t.chatbot.askHint}</p>
              </form>
            </>
          )}
        </section>

        <aside id="cb-pane-cites" className={`cb-ctx${on('cites')}`} aria-labelledby="cb-ctx-title">
          <div className="cb-pane-head"><h2 id="cb-ctx-title">{t.chatbot.cites}</h2><span className="cb-sample">{t.student.sample}</span></div>
          <div className="cb-ctx-body">
            {cite ? (
              <>
                <div className="cb-ctx-src">
                  <span className="cb-src-kind"><span className={`cb-k cb-k-${citeSrc?.kind ?? 'own'}`} aria-hidden="true" />{t.chatbot.citeN(cite.n)}{citeSrc && ` · ${t.chatbot.kind[citeSrc.kind]}`}</span>
                  <strong>{citeSrc?.title ?? cite.c.source}</strong>
                  <span className="muted">{cite.c.where}</span>
                </div>
                <blockquote>{cite.c.before}<mark>{cite.c.quote}</mark>{cite.c.after}</blockquote>
              </>
            ) : <p className="muted">{t.chatbot.citeHint}</p>}
            <p className="cb-hint">{t.chatbot.noRetrieval}</p>
            <button type="button" className="cb-to-chat" onClick={() => setTab('chat')}><Icon name="back" size={16} /> {t.chatbot.tabs.chat}</button>
          </div>
          <dl className="cb-facts">
            <dt>{t.chatbot.sources}</dt><dd>{project.sources.length}</dd>
            <dt>{t.chatbot.sessions}</dt><dd>{sessions.length}</dd>
            <dt>{t.chatbot.updated}</dt><dd>{project.updated}</dd>
          </dl>
        </aside>
      </div>
    </div>
  );
}
