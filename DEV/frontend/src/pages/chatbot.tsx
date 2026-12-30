import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { Link } from 'react-router';
import { api, ApiError, type Consents } from '../lib/api';
import { clip } from '../lib/clip';
import { useI18n } from '../lib/i18n';
import { Markdown } from '../components/markdown';
import { Icon, order } from '../components/ui';
import './practice.css';

/** `failed`: an error notice shown in the chat, never sent back to the LLM as history. */
type Turn = { from: 'me' | 'ai'; text: string; failed?: boolean };

/** One conversation with the real LLM via /api/chat, kept until the page is left. */
export function ChatbotPage() {
  const { t } = useI18n();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState(false);
  const consents = useQuery({ queryKey: ['consents'], queryFn: () => api.get<Consents>('/api/consents') });
  const msgs = useRef<HTMLDivElement>(null);
  useEffect(() => { msgs.current?.scrollTo({ top: msgs.current.scrollHeight }); }, [turns.length, pending]);

  const aiOn = consents.data?.current.ai_processing;
  const send = async (e: FormEvent) => {
    e.preventDefault();
    const q = draft.trim();
    if (!q || pending) return;
    const mine: Turn = { from: 'me', text: q };
    const history = [...turns, mine].filter((m) => !m.failed);
    setTurns((all) => [...all, mine]);
    setDraft('');
    setPending(true);
    try {
      // The API takes at most 20 messages of 1000 characters; older turns are dropped.
      const messages = history.slice(-20).map((m) => ({ role: m.from === 'me' ? 'user' : 'assistant', text: clip(m.text, 1000) }));
      const res = await api.post<{ reply: string }>('/api/chat', { messages });
      setTurns((all) => [...all, { from: 'ai', text: res.reply }]);
    } catch (err) {
      const text = !(err instanceof ApiError) ? t.chatbot.failed : err.code === 'exam_in_progress' ? t.chatbot.examInProgress : err.status === 429 ? t.chatbot.busy : t.chatbot.failed;
      setTurns((all) => [...all, { from: 'ai', text, failed: true }]);
    } finally {
      setPending(false);
    }
  };
  // Enter sends, Shift+Enter breaks the line; never while an IME (Vietnamese Telex) is composing.
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); e.currentTarget.form?.requestSubmit(); }
  };

  return (
    <div className="cb-ws in" style={order(1)}>
      <div className="cb-ws-head">
        <h1>{t.chatbot.title}</h1>
        <span className="tag tag-live">AI</span>
      </div>
      <div className="cb-chat">
        {consents.isLoadingError ? (
          <p className="cb-state" role="status">{t.chatbot.aiDown}</p>
        ) : consents.data && !aiOn ? (
          <div className="cb-state" role="status">
            <h2>{t.chatbot.aiOffTitle}</h2>
            <p>{t.chatbot.aiOff}</p>
            <Link className="button-link cb-cta" to="/settings" viewTransition>{t.nav.settings} <Icon name="arrow" /></Link>
          </div>
        ) : (
          <>
            <div className="cb-msgs" ref={msgs} aria-live="polite">
              {!turns.length && <div className="cb-ai"><span className="cb-who">{t.chatbot.ai}</span><p>{t.chatbot.greet}</p></div>}
              {turns.map((m, i) => m.from === 'me' ? (
                <div key={i} className="cb-me"><span className="sr-only">{t.chatbot.you}: </span>{m.text}</div>
              ) : m.failed ? (
                <p key={i} className="cb-failed" role="alert">{m.text}</p>
              ) : (
                <div key={i} className="cb-ai">
                  <span className="cb-who">{t.chatbot.ai}</span>
                  <Markdown text={m.text} />
                </div>
              ))}
              {pending && <div className="cb-ai"><span className="cb-who">{t.chatbot.ai}</span><p className="muted">{t.chatbot.thinking}</p></div>}
            </div>
            <form className="cb-composer" onSubmit={send}>
              {!turns.length && (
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
      </div>
    </div>
  );
}
