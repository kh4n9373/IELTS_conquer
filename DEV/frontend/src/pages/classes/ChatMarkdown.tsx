import { Fragment } from 'react';
import { parseChatMarkdown, type ChatInlineToken } from '../../lib/class-chat-utils';

function renderTokens(tokens: ChatInlineToken[]) {
  return tokens.map((tok, i) => {
    switch (tok.kind) {
      case 'bold':
        return <strong key={i}>{tok.text}</strong>;
      case 'italic':
        return <em key={i}>{tok.text}</em>;
      case 'code':
        return <code key={i}>{tok.text}</code>;
      case 'mention':
        return (
          <span key={i} className="ch-mention">
            {tok.text}
          </span>
        );
      case 'link':
        return (
          <a key={i} href={tok.href} target="_blank" rel="noopener noreferrer">
            {tok.text}
          </a>
        );
      default:
        return <Fragment key={i}>{tok.text}</Fragment>;
    }
  });
}

export function ChatMarkdown({ text }: { text: string }) {
  const blocks = parseChatMarkdown(text);
  return (
    <div className="ch-msg-body">
      {blocks.map((block, bi) => {
        if (block.type === 'ul') {
          return (
            <ul key={bi}>
              {block.lines.map((line, li) => (
                <li key={li}>{renderTokens(line)}</li>
              ))}
            </ul>
          );
        }
        if (block.type === 'ol') {
          return (
            <ol key={bi} start={block.start}>
              {block.lines.map((line, li) => (
                <li key={li}>{renderTokens(line)}</li>
              ))}
            </ol>
          );
        }
        return (
          <p key={bi}>
            {block.lines.map((line, li) => (
              <Fragment key={li}>
                {li > 0 && <br />}
                {renderTokens(line)}
              </Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}
