/** Pure helpers for Class Chat: safe Markdown parsing, reconnect backoff, message dedupe/merge, and unread counts. */

export const CHAT_REACTIONS = ['👍', '❤️', '😂', '🙏', '🔥'] as const;
export const MAX_CHAT_ATTACHMENTS = 5;
export const EXAM_LOCKED_CLOSE_CODE = 4403;

export type ChatAttachment = {
  fileId: string;
  filename: string;
  mimeType: string;
  sizeBytes: number;
  position?: number;
};

export type ChatReaction = {
  emoji: string;
  count: number;
  reactedByMe: boolean;
};

export type ChatReplyPreview = {
  id: string;
  seq: number;
  senderId: string | null;
  senderName: string;
  body: string;
  deletedAt: string | null;
};

export type ChatMessage = {
  id: string;
  channelId: string;
  senderId: string | null;
  senderKind: 'user' | 'ai' | string;
  senderName: string;
  senderRole: string;
  clientMsgId: string | null;
  seq: number | null;
  body: string;
  replyToId: string | null;
  replyTo: ChatReplyPreview | null;
  isPinned: boolean;
  editedAt: string | null;
  deletedAt: string | null;
  createdAt: string | null;
  attachments: ChatAttachment[];
  reactions: ChatReaction[];
  status?: 'pending' | 'sent' | 'failed';
  errorCode?: string;
};

export type ChatInlineToken =
  | { kind: 'text'; text: string }
  | { kind: 'bold'; text: string }
  | { kind: 'italic'; text: string }
  | { kind: 'code'; text: string }
  | { kind: 'mention'; text: string }
  | { kind: 'link'; text: string; href: string };

export type ChatMarkdownBlock = {
  type: 'p' | 'ul' | 'ol';
  lines: ChatInlineToken[][];
  start?: number;
};

function isSafeHttpUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

// Combined tokenizer: inline code, markdown link, raw http(s) URL, bold, italic, @AI/@PANXG mention.
// Never interprets HTML tags; unmatched text stays plain text tokens.
const INLINE_RE =
  /`([^`\n]+)`|\[([^\]\n]+)\]\(([^)\s]+)\)|(https?:\/\/[^\s<>"'`]+)|\*\*([^*\n]+)\*\*|(?<!\*)\*([^*\n]+)\*(?!\*)|(?<!\w)(@(?:AI|PANXG))(?!\w)/gi;

export function parseInlineTokens(line: string): ChatInlineToken[] {
  const out: ChatInlineToken[] = [];
  let cursor = 0;
  INLINE_RE.lastIndex = 0;

  let match: RegExpExecArray | null;
  while ((match = INLINE_RE.exec(line)) !== null) {
    const start = match.index;
    if (start > cursor) {
      out.push({ kind: 'text', text: line.slice(cursor, start) });
    }

    if (match[1] !== undefined) {
      out.push({ kind: 'code', text: match[1] });
    } else if (match[2] !== undefined && match[3] !== undefined) {
      const label = match[2];
      const href = match[3];
      if (isSafeHttpUrl(href)) {
        out.push({ kind: 'link', text: label, href });
      } else {
        out.push({ kind: 'text', text: match[0] });
      }
    } else if (match[4] !== undefined) {
      // Trim trailing sentence punctuation from bare URLs
      const rawUrl = match[4];
      const trimmed = rawUrl.replace(/[.,;:!?)]+$/, '');
      const trailing = rawUrl.slice(trimmed.length);
      if (isSafeHttpUrl(trimmed)) {
        out.push({ kind: 'link', text: trimmed, href: trimmed });
        if (trailing) out.push({ kind: 'text', text: trailing });
      } else {
        out.push({ kind: 'text', text: rawUrl });
      }
    } else if (match[5] !== undefined) {
      out.push({ kind: 'bold', text: match[5] });
    } else if (match[6] !== undefined) {
      out.push({ kind: 'italic', text: match[6] });
    } else if (match[7] !== undefined) {
      out.push({ kind: 'mention', text: match[7] });
    }

    cursor = start + match[0].length;
  }

  if (cursor < line.length) {
    out.push({ kind: 'text', text: line.slice(cursor) });
  }
  return out;
}

export function parseChatMarkdown(src: string): ChatMarkdownBlock[] {
  const blocks: ChatMarkdownBlock[] = [];
  let cur: ChatMarkdownBlock | undefined;

  for (const raw of src.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) {
      cur = undefined;
      continue;
    }
    const ul = /^[-*•]\s+(.*)$/.exec(line);
    const ol = /^(\d+)[.)]\s+(.*)$/.exec(line);
    const h = /^#{1,6}\s+(.*)$/.exec(line);
    const type: ChatMarkdownBlock['type'] = ul ? 'ul' : ol ? 'ol' : 'p';
    const content = ul
      ? parseInlineTokens(ul[1] ?? '')
      : ol
        ? parseInlineTokens(ol[2] ?? '')
        : h
          ? [{ kind: 'bold' as const, text: h[1] ?? '' }]
          : parseInlineTokens(line);

    if (cur?.type !== type) {
      cur = ol ? { type, start: Number(ol[1]), lines: [] } : { type, lines: [] };
      blocks.push(cur);
    }
    cur.lines.push(content);
  }
  return blocks;
}

/** Exponential backoff with bounded positive jitter: 1s -> 2s -> 4s -> 8s -> 16s -> max 30s. */
export function reconnectDelayMs(attempt: number, rng: () => number = Math.random): number {
  const safeAttempt = Math.max(0, Math.floor(attempt));
  const base = Math.min(30_000, 1000 * 2 ** Math.min(safeAttempt, 5));
  const jitter = Math.floor(Math.max(0, Math.min(1, rng())) * Math.min(1000, base * 0.25));
  return Math.min(30_000, base + jitter);
}

/** Merges incoming server messages into the current list, deduplicating by `id` and `clientMsgId` and sorting by `seq`. */
export function mergeChatMessages(
  existing: readonly ChatMessage[],
  incoming: readonly ChatMessage[],
): ChatMessage[] {
  const byId = new Map<string, ChatMessage>();
  const idByClientMsgId = new Map<string, string>();

  const upsert = (msg: ChatMessage) => {
    // If an optimistic or older entry shares clientMsgId, replace it so we never duplicate.
    if (msg.clientMsgId) {
      const prevId = idByClientMsgId.get(msg.clientMsgId);
      if (prevId && prevId !== msg.id) {
        const prev = byId.get(prevId);
        // Prefer persisted (seq !== null) over pending (seq === null)
        if (prev && prev.seq !== null && msg.seq === null) {
          return;
        }
        byId.delete(prevId);
      }
      idByClientMsgId.set(msg.clientMsgId, msg.id);
    }
    const normalized: ChatMessage =
      msg.seq !== null ? { ...msg, status: 'sent', errorCode: undefined } : msg;
    byId.set(normalized.id, normalized);
  };

  for (const m of existing) upsert(m);
  for (const m of incoming) upsert(m);

  const list = Array.from(byId.values());
  list.sort((a, b) => {
    if (a.seq !== null && b.seq !== null) return a.seq - b.seq;
    if (a.seq !== null) return -1;
    if (b.seq !== null) return 1;
    return (a.createdAt ?? '').localeCompare(b.createdAt ?? '');
  });
  return list;
}

/** Reconciles a `message.ack` frame with an optimistic pending message. */
export function reconcileAck(
  existing: readonly ChatMessage[],
  ack: { clientMsgId: string; messageId: string; seq: number },
): ChatMessage[] {
  const alreadyPersisted = existing.some((m) => m.id === ack.messageId);
  const next = existing
    .filter((m) => !(alreadyPersisted && m.clientMsgId === ack.clientMsgId && m.id !== ack.messageId))
    .map((m) =>
      m.clientMsgId === ack.clientMsgId
        ? { ...m, id: ack.messageId, seq: ack.seq, status: 'sent' as const, errorCode: undefined }
        : m,
    );
  return mergeChatMessages(next, []);
}

export function unreadByClass(
  channels: readonly { classId: string; unreadCount: number }[],
): Record<string, number> {
  const map: Record<string, number> = {};
  for (const ch of channels) {
    map[ch.classId] = (map[ch.classId] ?? 0) + Math.max(0, ch.unreadCount);
  }
  return map;
}
