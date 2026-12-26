import { createElement, Fragment } from 'react';
import { parseMarkdown, type Run } from '../lib/markdown';

/** Bold, lists and line breaks from model output, rendered as React text (never as HTML). */
export function Markdown({ text }: { text: string }) {
  const line = (l: Run[]) => l.map((r, i) => (r.bold ? <strong key={i}>{r.text}</strong> : r.text));
  return (
    <div className="cb-md">
      {parseMarkdown(text).map((b, i) => b.type === 'p'
        ? <p key={i}>{b.lines.map((l, j) => <Fragment key={j}>{j > 0 && <br />}{line(l)}</Fragment>)}</p>
        : createElement(b.type, { key: i, start: b.start }, b.lines.map((l, j) => <li key={j}>{line(l)}</li>)))}
    </div>
  );
}
