import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react';
import { ErrorAlert, Loading, useConfirm } from '../../components/ui';
import { ApiError, type ClassDetail, type ClassTeacher, type Me } from '../../lib/api';
import { classChatApi, type ChatChannel } from '../../lib/class-chat-api';
import {
  CHAT_REACTIONS,
  MAX_CHAT_ATTACHMENTS,
  mergeChatMessages,
  reconcileAck,
  type ChatAttachment,
  type ChatMessage,
} from '../../lib/class-chat-utils';
import { ClassChatWsClient, type ChatWsEvent, type ChatWsStatus } from '../../lib/class-chat-ws';
import { classHubApi } from '../../lib/class-hub-api';
import {
  ALLOWED_FILE_ACCEPT,
  classMonogram,
  fileKind,
  formatBytes,
  isExamLockedCode,
  MAX_CLASS_FILE_BYTES,
  type FileKind,
} from '../../lib/class-hub-utils';
import { useI18n } from '../../lib/i18n';
import { ChatMarkdown } from './ChatMarkdown';

export type ChatChannelKind = 'general' | 'ai';

type AiStreamBubble = {
  streamId: string;
  replyToId?: string;
  text: string;
  thinking: boolean;
};

type AttachmentPreview = {
  att: ChatAttachment;
  kind: FileKind;
  url: string | null;
  loading: boolean;
  error: unknown;
};

function makeClientMsgId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
  });
}

function formatMsgTime(iso: string | null, lang: 'vi' | 'en'): string {
  if (!iso) return '';
  try {
    return new Intl.DateTimeFormat(lang === 'vi' ? 'vi-VN' : 'en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      day: '2-digit',
      month: '2-digit',
      timeZone: 'Asia/Ho_Chi_Minh',
    }).format(new Date(iso));
  } catch {
    return '';
  }
}

function attBadgeLabel(kind: FileKind): string {
  switch (kind) {
    case 'pdf':
      return 'PDF';
    case 'audio':
      return 'MP3';
    case 'docx':
      return 'DOC';
    case 'image':
      return 'IMG';
    default:
      return 'FILE';
  }
}

export function ChatTab({
  cls,
  me,
  teachers,
  channelKind,
  channels,
  channelsLoading,
  channelsError,
  onChannelsChange,
  onGoAssignments,
}: {
  cls: ClassDetail;
  me: Me;
  teachers: ClassTeacher[];
  channelKind: ChatChannelKind;
  channels: ChatChannel[];
  channelsLoading: boolean;
  channelsError: unknown;
  onChannelsChange: () => void;
  onGoAssignments: () => void;
}) {
  const { t, lang } = useI18n();
  const { ask, dialog } = useConfirm();

  const channel = useMemo(
    () =>
      channels.find((c) => c.classId === cls.id && c.isDefault) ??
      channels.find((c) => c.classId === cls.id) ??
      null,
    [channels, cls.id],
  );
  const channelId = channel?.id ?? null;

  const isTeacher = me.role === 'teacher';
  const myPerms = cls.myPermissions ?? [];
  const canModerate = isTeacher || myPerms.includes('chat.moderate');
  const canAnnounce = isTeacher || myPerms.includes('chat.announce');
  const isAiView = channelKind === 'ai';

  const [wsStatus, setWsStatus] = useState<ChatWsStatus>('connecting');
  const [examLocked, setExamLocked] = useState(false);
  const [archivedLive, setArchivedLive] = useState(cls.status !== 'active');
  const [mutedForStudents, setMutedForStudents] = useState(channel?.mutedForStudents ?? false);
  const [removedNotice, setRemovedNotice] = useState(false);

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [loadError, setLoadError] = useState<unknown>(null);

  const [searchInput, setSearchInput] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<ChatMessage[] | null>(null);
  const [searching, setSearching] = useState(false);

  const [onlineIds, setOnlineIds] = useState<string[]>([]);
  const [typingUsers, setTypingUsers] = useState<Record<string, number>>({});
  const [aiStreams, setAiStreams] = useState<Record<string, AiStreamBubble>>({});
  const [aiErrorNotice, setAiErrorNotice] = useState<string | null>(null);

  const [draft, setDraft] = useState('');
  const [draftFiles, setDraftFiles] = useState<File[]>([]);
  const [uploadingFiles, setUploadingFiles] = useState(false);
  const [composerError, setComposerError] = useState<string | null>(null);
  const [replyTo, setReplyTo] = useState<ChatMessage | null>(null);
  const [editingMsg, setEditingMsg] = useState<ChatMessage | null>(null);
  const [editDraft, setEditDraft] = useState('');
  const [editBusy, setEditBusy] = useState(false);
  const [highlightedId, setHighlightedId] = useState<string | null>(null);
  const [preview, setPreview] = useState<AttachmentPreview | null>(null);

  const wsRef = useRef<ClassChatWsClient | null>(null);
  const streamRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const maxSeqRef = useRef(0);
  const lastMarkedSeqRef = useRef(0);
  const shouldStickBottomRef = useRef(true);
  const restoreScrollRef = useRef<{ height: number; top: number } | null>(null);
  const typingSentRef = useRef(false);
  const typingIdleTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const memberNameMap = useMemo(() => {
    const map = new Map<string, string>();
    map.set(me.id, me.displayName);
    for (const tc of teachers) map.set(tc.id, tc.displayName);
    for (const m of cls.members ?? []) map.set(m.id, m.displayName);
    return map;
  }, [me.id, me.displayName, teachers, cls.members]);

  const ownerIds = useMemo(
    () => new Set(teachers.filter((tc) => tc.role === 'owner').map((tc) => tc.id)),
    [teachers],
  );
  const coTeacherIds = useMemo(
    () => new Set(teachers.filter((tc) => tc.role === 'co_teacher').map((tc) => tc.id)),
    [teachers],
  );

  // Sync archived / muted flags when class or channel prop updates
  useEffect(() => {
    setArchivedLive(cls.status !== 'active' || Boolean(channel?.archived));
  }, [cls.status, channel?.archived]);

  useEffect(() => {
    if (channel) setMutedForStudents(channel.mutedForStudents);
  }, [channel?.id, channel?.mutedForStudents]);

  // Detect exam lock from channels query error
  useEffect(() => {
    if (channelsError instanceof ApiError && isExamLockedCode(channelsError.code)) {
      setExamLocked(true);
    }
  }, [channelsError]);

  // Reset per-channel state when switching classes/channels
  useEffect(() => {
    setMessages([]);
    setHasMore(false);
    setLoadError(null);
    setSearchInput('');
    setSearchQuery('');
    setSearchResults(null);
    setAiStreams({});
    setAiErrorNotice(null);
    setReplyTo(null);
    setEditingMsg(null);
    setDraftFiles([]);
    setComposerError(null);
    setRemovedNotice(false);
    maxSeqRef.current = 0;
    lastMarkedSeqRef.current = channel?.lastReadSeq ?? 0;
    shouldStickBottomRef.current = true;
  }, [channelId]);

  // Track max persisted seq and mark read monotonically
  const markReadIfNeeded = useCallback(
    (list: readonly ChatMessage[]) => {
      if (!channelId || examLocked) return;
      let maxSeq = maxSeqRef.current;
      for (const m of list) {
        if (m.seq !== null && m.seq > maxSeq) maxSeq = m.seq;
      }
      maxSeqRef.current = maxSeq;
      if (maxSeq > lastMarkedSeqRef.current) {
        lastMarkedSeqRef.current = maxSeq;
        void classChatApi
          .markRead(channelId, maxSeq)
          .then(() => onChannelsChange())
          .catch(() => {
            // Non-blocking: will retry on next message or visit.
          });
      }
    },
    [channelId, examLocked, onChannelsChange],
  );

  // Initial message load
  useEffect(() => {
    if (!channelId || examLocked) return;
    let cancelled = false;
    setLoadingHistory(true);
    setLoadError(null);
    void classChatApi
      .listMessages(channelId, { limit: 50 })
      .then((page) => {
        if (cancelled) return;
        setMessages(mergeChatMessages([], page.messages));
        setHasMore(page.hasMore);
        shouldStickBottomRef.current = true;
        markReadIfNeeded(page.messages);
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof ApiError && isExamLockedCode(err.code)) {
          setExamLocked(true);
        } else {
          setLoadError(err);
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingHistory(false);
      });
    return () => {
      cancelled = true;
    };
  }, [channelId, examLocked, markReadIfNeeded]);

  // Presence polling (matches 30s heartbeat)
  useEffect(() => {
    if (!channelId || examLocked) return;
    let cancelled = false;
    const loadPresence = () => {
      void classChatApi
        .getPresence(cls.id)
        .then((ids) => {
          if (!cancelled) setOnlineIds(ids);
        })
        .catch((err) => {
          if (!cancelled && err instanceof ApiError && isExamLockedCode(err.code)) {
            setExamLocked(true);
          }
        });
    };
    loadPresence();
    const timer = setInterval(loadPresence, 30_000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [cls.id, channelId, examLocked]);

  // Debounced search
  useEffect(() => {
    const timer = setTimeout(() => setSearchQuery(searchInput.trim()), 300);
    return () => clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    if (!channelId || !searchQuery) {
      setSearchResults(null);
      setSearching(false);
      return;
    }
    let cancelled = false;
    setSearching(true);
    void classChatApi
      .listMessages(channelId, { q: searchQuery, limit: 50 })
      .then((page) => {
        if (!cancelled) setSearchResults(page.messages);
      })
      .catch((err) => {
        if (!cancelled && err instanceof ApiError && isExamLockedCode(err.code)) {
          setExamLocked(true);
        }
      })
      .finally(() => {
        if (!cancelled) setSearching(false);
      });
    return () => {
      cancelled = true;
    };
  }, [channelId, searchQuery]);

  // Expire stale typing indicators every second
  useEffect(() => {
    const timer = setInterval(() => {
      const now = Date.now();
      setTypingUsers((prev) => {
        let changed = false;
        const next: Record<string, number> = {};
        for (const [uid, exp] of Object.entries(prev)) {
          if (exp > now) next[uid] = exp;
          else changed = true;
        }
        return changed ? next : prev;
      });
    }, 1000);
    return () => clearInterval(timer);
  }, []);

  // WebSocket lifecycle & event handling
  useEffect(() => {
    if (!channelId || examLocked) return;
    const client = new ClassChatWsClient();
    wsRef.current = client;

    const unsubStatus = client.onStatus((st) => {
      setWsStatus(st);
      if (st === 'exam_locked') setExamLocked(true);
    });

    const unsubEvent = client.onEvent((ev: ChatWsEvent) => {
      if (ev.type === 'connected') {
        if (ev.isReconnect && maxSeqRef.current > 0) {
          void classChatApi
            .listMessages(channelId, { afterSeq: maxSeqRef.current, limit: 100 })
            .then((page) => {
              if (page.messages.length > 0) {
                setMessages((prev) => {
                  const merged = mergeChatMessages(prev, page.messages);
                  markReadIfNeeded(merged);
                  return merged;
                });
              }
            })
            .catch((err) => {
              if (err instanceof ApiError && isExamLockedCode(err.code)) setExamLocked(true);
            });
        }
        return;
      }

      if (ev.type === 'class_archived' && ev.classId === cls.id) {
        setArchivedLive(true);
        return;
      }
      if (ev.type === 'channel_removed' && ev.classId === cls.id) {
        setRemovedNotice(true);
        return;
      }

      if ('channelId' in ev && ev.channelId !== channelId) {
        if (ev.type === 'message.created') onChannelsChange();
        return;
      }

      switch (ev.type) {
        case 'typing':
          if (ev.userId !== me.id) {
            setTypingUsers((prev) => {
              const next = { ...prev };
              if (ev.isTyping) next[ev.userId] = Date.now() + 4500;
              else delete next[ev.userId];
              return next;
            });
          }
          break;

        case 'message.ack':
          setMessages((prev) => {
            const next = reconcileAck(prev, ev);
            markReadIfNeeded(next);
            return next;
          });
          break;

        case 'message.created':
          if (ev.streamId) {
            setAiStreams((prev) => {
              if (!(ev.streamId! in prev)) return prev;
              const next = { ...prev };
              delete next[ev.streamId!];
              return next;
            });
          }
          if (ev.message.senderId && ev.message.senderId !== me.id) {
            setTypingUsers((prev) => {
              if (!(ev.message.senderId! in prev)) return prev;
              const next = { ...prev };
              delete next[ev.message.senderId!];
              return next;
            });
          }
          setMessages((prev) => {
            const merged = mergeChatMessages(prev, [ev.message]);
            markReadIfNeeded(merged);
            return merged;
          });
          break;

        case 'message.updated':
          setMessages((prev) =>
            prev.map((m) => (m.id === ev.message.id ? { ...ev.message, status: 'sent' } : m)),
          );
          break;

        case 'message.deleted':
          setMessages((prev) =>
            prev.map((m) =>
              m.id === ev.messageId
                ? { ...m, body: '', deletedAt: ev.deletedAt, isPinned: false, attachments: [] }
                : m,
            ),
          );
          break;

        case 'message.pinned':
          setMessages((prev) =>
            prev.map((m) => (m.id === ev.messageId ? { ...m, isPinned: ev.isPinned } : m)),
          );
          break;

        case 'reaction.updated':
          setMessages((prev) =>
            prev.map((m) => {
              if (m.id !== ev.messageId) return m;
              const prevMine = new Set(
                m.reactions.filter((r) => r.reactedByMe).map((r) => r.emoji),
              );
              if (ev.userId === me.id) {
                if (ev.reacted) prevMine.add(ev.emoji);
                else prevMine.delete(ev.emoji);
              }
              return {
                ...m,
                reactions: ev.reactions.map((r) => ({
                  emoji: r.emoji,
                  count: r.count,
                  reactedByMe: prevMine.has(r.emoji),
                })),
              };
            }),
          );
          break;

        case 'channel.muted':
          setMutedForStudents(ev.mutedForStudents);
          onChannelsChange();
          break;

        case 'ai.thinking':
          setAiErrorNotice(null);
          setAiStreams((prev) => ({
            ...prev,
            [ev.streamId]: {
              streamId: ev.streamId,
              replyToId: ev.replyToId,
              text: '',
              thinking: true,
            },
          }));
          break;

        case 'ai.chunk':
          setAiStreams((prev) => {
            const cur = prev[ev.streamId] ?? {
              streamId: ev.streamId,
              text: '',
              thinking: false,
            };
            return {
              ...prev,
              [ev.streamId]: {
                ...cur,
                thinking: false,
                text: cur.text + ev.delta,
              },
            };
          });
          break;

        case 'ai.error': {
          if (ev.streamId) {
            setAiStreams((prev) => {
              const next = { ...prev };
              delete next[ev.streamId!];
              return next;
            });
          }
          const friendly = t.errors[ev.code] ?? t.errors.ai_provider_error ?? t.errors.fallback;
          setAiErrorNotice(friendly);
          break;
        }

        case 'error':
          if (ev.clientMsgId) {
            setMessages((prev) =>
              prev.map((m) =>
                m.clientMsgId === ev.clientMsgId
                  ? { ...m, status: 'failed', errorCode: ev.code }
                  : m,
              ),
            );
          }
          setComposerError(t.errors[ev.code] ?? t.errors.fallback);
          break;
      }
    });

    client.connect();

    return () => {
      unsubStatus();
      unsubEvent();
      client.disconnect();
      wsRef.current = null;
    };
  }, [channelId, cls.id, examLocked, me.id, markReadIfNeeded, onChannelsChange, t.errors]);

  // Close attachment preview modal on Escape
  useEffect(() => {
    if (!preview) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPreview(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [preview]);

  // Scroll management: preserve scroll on load-older, otherwise stick to bottom when near bottom
  const displayedMessages = useMemo(() => {
    if (searchResults !== null) return searchResults;
    if (!isAiView) return messages;
    const aiTriggerIds = new Set<string>();
    for (const m of messages) {
      if (m.senderKind === 'ai' && m.replyToId) aiTriggerIds.add(m.replyToId);
    }
    for (const s of Object.values(aiStreams)) {
      if (s.replyToId) aiTriggerIds.add(s.replyToId);
    }
    return messages.filter(
      (m) =>
        m.senderKind === 'ai' ||
        aiTriggerIds.has(m.id) ||
        /(?<!\w)@(?:ai|panxg)(?!\w)/i.test(m.body),
    );
  }, [searchResults, isAiView, messages, aiStreams]);

  const activeStreams = useMemo(() => Object.values(aiStreams), [aiStreams]);

  useLayoutEffect(() => {
    const el = streamRef.current;
    if (!el) return;
    if (restoreScrollRef.current) {
      const { height, top } = restoreScrollRef.current;
      el.scrollTop = el.scrollHeight - height + top;
      restoreScrollRef.current = null;
      return;
    }
    if (shouldStickBottomRef.current) {
      el.scrollTop = el.scrollHeight;
    }
  }, [displayedMessages.length, activeStreams, channelKind]);

  const onStreamScroll = () => {
    const el = streamRef.current;
    if (!el) return;
    shouldStickBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 140;
  };

  const loadOlder = async () => {
    if (!channelId || loadingOlder || !hasMore) return;
    const oldestSeq = messages.find((m) => m.seq !== null)?.seq;
    if (!oldestSeq) return;
    const el = streamRef.current;
    if (el) {
      restoreScrollRef.current = { height: el.scrollHeight, top: el.scrollTop };
    }
    setLoadingOlder(true);
    try {
      const page = await classChatApi.listMessages(channelId, {
        beforeSeq: oldestSeq,
        limit: 50,
      });
      setMessages((prev) => mergeChatMessages(prev, page.messages));
      setHasMore(page.hasMore);
    } catch (err) {
      restoreScrollRef.current = null;
      if (err instanceof ApiError && isExamLockedCode(err.code)) setExamLocked(true);
      else setLoadError(err);
    } finally {
      setLoadingOlder(false);
    }
  };

  const pinnedMessages = useMemo(
    () => messages.filter((m) => m.isPinned && !m.deletedAt),
    [messages],
  );
  const latestPinned = pinnedMessages[pinnedMessages.length - 1] ?? null;

  const jumpToMessage = (messageId: string) => {
    const node = streamRef.current?.querySelector(`[data-msg-id="${messageId}"]`);
    if (node instanceof HTMLElement) {
      node.scrollIntoView({ behavior: 'smooth', block: 'center' });
      setHighlightedId(messageId);
      setTimeout(() => setHighlightedId((cur) => (cur === messageId ? null : cur)), 2000);
    }
  };

  const stopTypingSignal = () => {
    if (typingIdleTimerRef.current) {
      clearTimeout(typingIdleTimerRef.current);
      typingIdleTimerRef.current = null;
    }
    if (typingSentRef.current && channelId) {
      wsRef.current?.sendTyping(channelId, false);
      typingSentRef.current = false;
    }
  };

  const onDraftChange = (value: string) => {
    setDraft(value);
    setComposerError(null);
    if (!channelId || !value.trim()) {
      stopTypingSignal();
      return;
    }
    if (!typingSentRef.current) {
      wsRef.current?.sendTyping(channelId, true);
      typingSentRef.current = true;
    }
    if (typingIdleTimerRef.current) clearTimeout(typingIdleTimerRef.current);
    typingIdleTimerRef.current = setTimeout(() => {
      stopTypingSignal();
    }, 2500);
  };

  const onPickFiles = (e: ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files ?? []);
    e.target.value = '';
    if (picked.length === 0) return;
    if (draftFiles.length + picked.length > MAX_CHAT_ATTACHMENTS) {
      setComposerError(t.classes.chat.attachLimit);
      return;
    }
    const oversized = picked.find((f) => f.size > MAX_CLASS_FILE_BYTES);
    if (oversized) {
      setComposerError(t.classes.fileTooLarge25);
      return;
    }
    setComposerError(null);
    setDraftFiles((prev) => [...prev, ...picked]);
  };

  const sendMessageNow = async (opts?: { overrideText?: string; forceAi?: boolean }) => {
    if (!channelId || archivedLive || removedNotice) return;
    const rawBody = (opts?.overrideText ?? draft).trim();
    const filesToSend = opts?.overrideText ? [] : draftFiles;
    if (!rawBody && filesToSend.length === 0) return;

    const askAi = Boolean(opts?.forceAi || isAiView);
    setComposerError(null);
    setAiErrorNotice(null);
    stopTypingSignal();

    let uploadedAttachments: ChatAttachment[] = [];
    if (filesToSend.length > 0) {
      setUploadingFiles(true);
      try {
        const items = await classChatApi.uploadAttachments(channelId, filesToSend);
        uploadedAttachments = items.map((a, idx) => ({
          fileId: a.fileId,
          filename: a.filename,
          mimeType: a.mimeType,
          sizeBytes: a.sizeBytes,
          position: idx,
        }));
      } catch (err) {
        if (err instanceof ApiError && isExamLockedCode(err.code)) {
          setExamLocked(true);
        } else if (err instanceof ApiError) {
          setComposerError(t.errors[err.code] ?? t.errors.fallback);
        } else {
          setComposerError(t.errors.network);
        }
        setUploadingFiles(false);
        return;
      } finally {
        setUploadingFiles(false);
      }
    }

    const clientMsgId = makeClientMsgId();
    const optimistic: ChatMessage = {
      id: `local-${clientMsgId}`,
      channelId,
      senderId: me.id,
      senderKind: 'user',
      senderName: me.displayName,
      senderRole: me.role,
      clientMsgId,
      seq: null,
      body: rawBody,
      replyToId: replyTo?.id ?? null,
      replyTo: replyTo
        ? {
            id: replyTo.id,
            seq: replyTo.seq ?? 0,
            senderId: replyTo.senderId,
            senderName: replyTo.senderName,
            body: replyTo.body.slice(0, 200),
            deletedAt: replyTo.deletedAt,
          }
        : null,
      isPinned: false,
      editedAt: null,
      deletedAt: null,
      createdAt: new Date().toISOString(),
      attachments: uploadedAttachments,
      reactions: [],
      status: 'pending',
    };

    const sent = wsRef.current?.sendMessage({
      channelId,
      clientMsgId,
      body: rawBody,
      replyToId: replyTo?.id ?? null,
      attachmentIds: uploadedAttachments.map((a) => a.fileId),
      askAi,
    });

    if (!sent) {
      setComposerError(t.classes.chat.reconnecting);
      return;
    }

    shouldStickBottomRef.current = true;
    setMessages((prev) => mergeChatMessages(prev, [optimistic]));
    if (!opts?.overrideText) {
      setDraft('');
      setDraftFiles([]);
    }
    setReplyTo(null);
  };

  const onComposerSubmit = (e: FormEvent) => {
    e.preventDefault();
    void sendMessageNow();
  };

  const onAskAiClick = () => {
    if (draft.trim()) {
      void sendMessageNow({ forceAi: true });
      return;
    }
    setDraft((prev) => (prev.startsWith('@AI ') ? prev : `@AI ${prev}`));
    inputRef.current?.focus();
  };

  const onComposerKeyDown = (e: ReactKeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape' && replyTo) {
      setReplyTo(null);
    }
  };

  const onToggleMute = async () => {
    if (!channelId || !isTeacher || archivedLive) return;
    try {
      const res = await classChatApi.toggleMute(channelId, !mutedForStudents);
      setMutedForStudents(res.mutedForStudents);
      onChannelsChange();
    } catch (err) {
      if (err instanceof ApiError) setComposerError(t.errors[err.code] ?? t.errors.fallback);
    }
  };

  const onToggleReaction = async (messageId: string, emoji: string) => {
    if (archivedLive) return;
    try {
      await classChatApi.toggleReaction(messageId, emoji);
    } catch (err) {
      if (err instanceof ApiError && isExamLockedCode(err.code)) setExamLocked(true);
    }
  };

  const onTogglePin = async (messageId: string) => {
    if (archivedLive || !canModerate) return;
    try {
      await classChatApi.togglePin(messageId);
    } catch (err) {
      if (err instanceof ApiError && isExamLockedCode(err.code)) setExamLocked(true);
    }
  };

  const onSaveEdit = async (e: FormEvent) => {
    e.preventDefault();
    if (!editingMsg || editBusy) return;
    const trimmed = editDraft.trim();
    if (!trimmed) return;
    setEditBusy(true);
    try {
      await classChatApi.editMessage(editingMsg.id, trimmed);
      setEditingMsg(null);
      setEditDraft('');
    } catch (err) {
      if (err instanceof ApiError) setComposerError(t.errors[err.code] ?? t.errors.fallback);
    } finally {
      setEditBusy(false);
    }
  };

  const onDeleteMessage = (msg: ChatMessage) => {
    ask({
      title: t.classes.chat.deleteAsk,
      body: t.classes.chat.deleteBody,
      action: t.classes.chat.delete,
      run: () => {
        void classChatApi.deleteMessage(msg.id).catch((err) => {
          if (err instanceof ApiError && isExamLockedCode(err.code)) setExamLocked(true);
        });
      },
    });
  };

  const openAttachment = async (att: ChatAttachment) => {
    const kind = fileKind(att.mimeType, att.filename);
    if (kind === 'docx' || kind === 'other') {
      try {
        const { url } = await classHubApi.getFileUrl(cls.id, att.fileId);
        const a = document.createElement('a');
        a.href = url;
        a.download = att.filename;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        document.body.appendChild(a);
        a.click();
        a.remove();
      } catch (err) {
        if (err instanceof ApiError && isExamLockedCode(err.code)) setExamLocked(true);
        else if (err instanceof ApiError) setComposerError(t.errors[err.code] ?? t.errors.fallback);
      }
      return;
    }

    setPreview({ att, kind, url: null, loading: true, error: null });
    try {
      const { url } = await classHubApi.getFileUrl(cls.id, att.fileId);
      setPreview({ att, kind, url, loading: false, error: null });
    } catch (err) {
      if (err instanceof ApiError && isExamLockedCode(err.code)) {
        setPreview(null);
        setExamLocked(true);
      } else {
        setPreview({ att, kind, url: null, loading: false, error: err });
      }
    }
  };

  // Exam lock screen (stops reconnect, hides all chat content)
  if (examLocked) {
    return (
      <div className="ch-lock-wrap">
        <div className="ch-lock-card" role="alert">
          <span className="ch-lock-badge">
            <i aria-hidden="true" />
            <span>{t.classes.examLockBadge}</span>
          </span>
          <h3>{t.classes.chat.examLockTitle}</h3>
          <p>{t.classes.chat.examLockBody}</p>
          <div>
            <button type="button" className="ch-btn red" onClick={onGoAssignments}>
              {t.classes.chat.examLockAction}
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (channelsLoading && !channel) {
    return (
      <div className="ch-scroll">
        <Loading />
      </div>
    );
  }

  if (!channel) {
    return (
      <div className="ch-chat-center">
        <div className="ch-chat-card">
          <h3>{isAiView ? t.classes.channelAi : `# ${t.classes.channelGeneral}`}</h3>
          <p>{t.classes.chat.channelUnavailable}</p>
        </div>
      </div>
    );
  }

  const typingNames = Object.keys(typingUsers).map(
    (uid) => memberNameMap.get(uid) ?? t.classes.uploaderFallback,
  );
  const canPost = !archivedLive && !removedNotice && (!mutedForStudents || canAnnounce);

  return (
    <div className="ch-chat-wrap">
      {/* Top Channel Bar */}
      <div className="ch-chan-bar">
        <div className="ch-chan-left">
          <span className="ch-chan-desc">
            {isAiView ? t.classes.chatAiDesc : t.classes.chatGeneralDesc}
          </span>
          <span className="ch-online-pill">
            <i className="ch-dot-live" aria-hidden="true" />
            <span>{t.classes.chat.onlineCount(Math.max(1, onlineIds.length))}</span>
          </span>
          {wsStatus !== 'connected' && (
            <span className="ch-conn-pill" role="status">
              {wsStatus === 'reconnecting'
                ? t.classes.chat.reconnecting
                : wsStatus === 'connecting'
                  ? t.classes.chat.connecting
                  : t.classes.chat.offline}
            </span>
          )}
        </div>

        <div className="ch-chan-right">
          {!isAiView && (
            <div className="ch-search-box">
              <input
                type="search"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder={t.classes.chat.searchPlaceholder}
                aria-label={t.classes.chat.searchPlaceholder}
              />
              {searchInput && (
                <button
                  type="button"
                  className="ch-search-clear"
                  aria-label={t.classes.chat.searchClear}
                  onClick={() => setSearchInput('')}
                >
                  ×
                </button>
              )}
            </div>
          )}

          {isTeacher && !archivedLive && !isAiView && (
            <button
              type="button"
              className={`ch-mute-toggle${mutedForStudents ? ' on' : ''}`}
              aria-pressed={mutedForStudents}
              onClick={() => void onToggleMute()}
            >
              {mutedForStudents ? t.classes.chat.muteOn : t.classes.chat.muteOff}
            </button>
          )}
        </div>
      </div>

      {/* Pinned Message Banner */}
      {!isAiView && !searchQuery && latestPinned && (
        <div className="ch-pin-banner">
          <div className="ch-pin-body">
            <span className="ch-pin-tag">{t.classes.chat.pinnedLabel}</span>
            <span className="ch-pin-text">
              <strong>{latestPinned.senderName}:</strong> {latestPinned.body}
            </span>
          </div>
          <button
            type="button"
            className="ch-btn sec sm"
            onClick={() => jumpToMessage(latestPinned.id)}
          >
            {t.classes.chat.pinnedJump}
          </button>
        </div>
      )}

      {/* Scrollable Message Stream (middle only) */}
      <div className="ch-msg-stream" ref={streamRef} onScroll={onStreamScroll}>
        {!searchQuery && !isAiView && (
          <div className="ch-load-older-wrap">
            {hasMore ? (
              <button
                type="button"
                className="ch-load-older-btn"
                disabled={loadingOlder}
                onClick={() => void loadOlder()}
              >
                {loadingOlder ? t.classes.chat.loadingOlder : t.classes.chat.loadOlder}
              </button>
            ) : (
              messages.length > 0 && (
                <span className="ch-history-start">{t.classes.chat.historyStart}</span>
              )
            )}
          </div>
        )}

        {(loadingHistory || searching) && <Loading />}
        {loadError != null && <ErrorAlert error={loadError} />}

        {!loadingHistory && !searching && displayedMessages.length === 0 && activeStreams.length === 0 && (
          <div className="ch-chat-empty">
            {searchQuery
              ? t.classes.chat.searchEmpty
              : isAiView
                ? t.classes.chat.emptyAiChannel
                : t.classes.chat.emptyChannel}
          </div>
        )}

        {displayedMessages.map((msg) => {
          const isAi = msg.senderKind === 'ai';
          const isMine = msg.senderId === me.id;
          const isDeleted = msg.deletedAt !== null;
          const isOwnerTeacher = msg.senderId ? ownerIds.has(msg.senderId) : false;
          const isCoTeacher = msg.senderId ? coTeacherIds.has(msg.senderId) : false;
          const canEdit = !archivedLive && !isDeleted && isMine && !isAi && msg.seq !== null;
          const canDelete = !archivedLive && !isDeleted && (isMine || canModerate) && msg.seq !== null;
          const canPin = !archivedLive && !isDeleted && canModerate && msg.seq !== null;

          return (
            <article
              key={msg.id}
              data-msg-id={msg.id}
              className={`ch-msg${isAi ? ' is-ai' : ''}${
                msg.isPinned || highlightedId === msg.id ? ' is-pinned-hl' : ''
              }${msg.status === 'pending' ? ' is-pending' : ''}${
                msg.status === 'failed' ? ' is-failed' : ''
              }`}
            >
              <span
                className={`ch-msg-avatar${isAi ? ' ai' : isOwnerTeacher || isCoTeacher ? ' red' : ''}`}
                aria-hidden="true"
              >
                {isAi ? 'AI' : classMonogram(msg.senderName || 'U')}
              </span>

              <div className="ch-msg-content">
                <div className="ch-msg-head">
                  <span className="ch-msg-sender">{msg.senderName}</span>
                  {isAi && <span className="ch-role-badge ai">{t.classes.chat.aiBadge}</span>}
                  {!isAi && isOwnerTeacher && (
                    <span className="ch-role-badge owner">{t.classes.roleOwner}</span>
                  )}
                  {!isAi && !isOwnerTeacher && isCoTeacher && (
                    <span className="ch-role-badge co">{t.classes.roleCoTeacher}</span>
                  )}
                  {msg.isPinned && !isDeleted && (
                    <span className="ch-pin-inline">{t.classes.chat.pinnedLabel}</span>
                  )}
                  <span className="ch-msg-time">{formatMsgTime(msg.createdAt, lang)}</span>
                  {msg.editedAt && !isDeleted && (
                    <span className="ch-msg-meta">({t.classes.chat.edited})</span>
                  )}
                  {msg.status === 'pending' && (
                    <span className="ch-msg-meta">{t.classes.chat.sending}</span>
                  )}
                  {msg.status === 'failed' && (
                    <span className="ch-msg-meta is-err">{t.classes.chat.sendFailed}</span>
                  )}
                </div>

                {msg.replyTo && !isDeleted && (
                  <button
                    type="button"
                    className="ch-reply-quote"
                    onClick={() => jumpToMessage(msg.replyTo!.id)}
                  >
                    <strong>{msg.replyTo.senderName}</strong>
                    <span>
                      {msg.replyTo.deletedAt
                        ? t.classes.chat.deletedPlaceholder
                        : msg.replyTo.body}
                    </span>
                  </button>
                )}

                {isDeleted ? (
                  <p className="ch-msg-deleted">{t.classes.chat.deletedPlaceholder}</p>
                ) : editingMsg?.id === msg.id ? (
                  <form className="ch-edit-form" onSubmit={onSaveEdit}>
                    <input
                      type="text"
                      value={editDraft}
                      onChange={(e) => setEditDraft(e.target.value)}
                      maxLength={4000}
                      autoFocus
                      aria-label={t.classes.chat.editingLabel}
                    />
                    <button type="submit" className="ch-btn red sm" disabled={editBusy}>
                      {t.common.save}
                    </button>
                    <button
                      type="button"
                      className="ch-btn sec sm"
                      onClick={() => setEditingMsg(null)}
                    >
                      {t.common.cancel}
                    </button>
                  </form>
                ) : (
                  msg.body && <ChatMarkdown text={msg.body} />
                )}

                {/* Attachments */}
                {!isDeleted && msg.attachments.length > 0 && (
                  <div className="ch-att-row">
                    {msg.attachments.map((att) => {
                      const kind = fileKind(att.mimeType, att.filename);
                      return (
                        <button
                          key={att.fileId}
                          type="button"
                          className="ch-att-chip"
                          onClick={() => void openAttachment(att)}
                        >
                          <span className={`ch-file-badge ${kind}`} aria-hidden="true">
                            {attBadgeLabel(kind)}
                          </span>
                          <span className="ch-att-info">
                            <strong>{att.filename}</strong>
                            <span>
                              {formatBytes(att.sizeBytes)} ·{' '}
                              {kind === 'docx' || kind === 'other'
                                ? t.classes.downloadFile
                                : t.classes.previewOpen}
                            </span>
                          </span>
                        </button>
                      );
                    })}
                  </div>
                )}

                {isAi && !isDeleted && (
                  <div className="ch-ai-foot">{t.classes.chat.aiFooter}</div>
                )}

                {/* Reactions */}
                {!isDeleted && msg.reactions.length > 0 && (
                  <div className="ch-react-row">
                    {msg.reactions.map((r) => (
                      <button
                        key={r.emoji}
                        type="button"
                        className={`ch-react-pill${r.reactedByMe ? ' me' : ''}`}
                        disabled={archivedLive || msg.seq === null}
                        onClick={() => void onToggleReaction(msg.id, r.emoji)}
                      >
                        <span>{r.emoji}</span>
                        <span>{r.count}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* Hover / Focus Action Toolbar */}
              {!isDeleted && !archivedLive && msg.seq !== null && (
                <div className="ch-msg-actions" role="toolbar" aria-label={msg.senderName}>
                  {CHAT_REACTIONS.map((emoji) => (
                    <button
                      key={emoji}
                      type="button"
                      className="ch-msg-act-btn"
                      onClick={() => void onToggleReaction(msg.id, emoji)}
                    >
                      {emoji}
                    </button>
                  ))}
                  {canPost && (
                    <button
                      type="button"
                      className="ch-msg-act-btn"
                      onClick={() => {
                        setReplyTo(msg);
                        inputRef.current?.focus();
                      }}
                    >
                      {t.classes.chat.reply}
                    </button>
                  )}
                  {canEdit && (
                    <button
                      type="button"
                      className="ch-msg-act-btn"
                      onClick={() => {
                        setEditingMsg(msg);
                        setEditDraft(msg.body);
                      }}
                    >
                      {t.classes.chat.edit}
                    </button>
                  )}
                  {canPin && (
                    <button
                      type="button"
                      className="ch-msg-act-btn"
                      onClick={() => void onTogglePin(msg.id)}
                    >
                      {msg.isPinned ? t.classes.chat.unpin : t.classes.chat.pin}
                    </button>
                  )}
                  {canDelete && (
                    <button
                      type="button"
                      className="ch-msg-act-btn"
                      onClick={() => onDeleteMessage(msg)}
                    >
                      {t.classes.chat.delete}
                    </button>
                  )}
                </div>
              )}
            </article>
          );
        })}

        {/* Active @AI Streaming Bubbles */}
        {activeStreams.map((stream) => (
          <article key={stream.streamId} className="ch-msg is-ai" aria-live="polite">
            <span className="ch-msg-avatar ai" aria-hidden="true">
              AI
            </span>
            <div className="ch-msg-content">
              <div className="ch-msg-head">
                <span className="ch-msg-sender">{t.classes.channelAi}</span>
                <span className="ch-role-badge ai">{t.classes.chat.aiBadge}</span>
              </div>
              {stream.thinking && !stream.text ? (
                <p className="ch-msg-body">{t.classes.chat.aiThinking}</p>
              ) : (
                <div className="ch-msg-stream-live">
                  <ChatMarkdown text={stream.text} />
                  <span className="ch-ai-cursor" aria-hidden="true" />
                </div>
              )}
            </div>
          </article>
        ))}

        {/* Friendly @AI error notice */}
        {aiErrorNotice && (
          <div className="ch-ai-error-notice" role="status">
            <span>{aiErrorNotice}</span>
            <button
              type="button"
              className="ch-btn sec sm"
              onClick={() => setAiErrorNotice(null)}
            >
              {t.classes.previewClose}
            </button>
          </div>
        )}
      </div>

      {/* Typing Indicator */}
      <div className="ch-typing-bar" aria-live="polite">
        {typingNames.length > 0 && (
          <>
            <span className="ch-typing-dots" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <span>
              {typingNames.length === 1
                ? t.classes.chat.typingOne(typingNames[0]!)
                : t.classes.chat.typingMany(typingNames.slice(0, 3).join(', '))}
            </span>
          </>
        )}
      </div>

      {/* AI Suggestion Chips in Trợ lý AI lớp */}
      {isAiView && canPost && (
        <div className="ch-ai-chips">
          {t.classes.chat.aiChips.map((chip) => (
            <button
              key={chip}
              type="button"
              className="ch-ai-chip"
              onClick={() => void sendMessageNow({ overrideText: chip, forceAi: true })}
            >
              {chip}
            </button>
          ))}
        </div>
      )}

      {/* Pinned Bottom Composer */}
      <div className="ch-composer-wrap">
        {archivedLive ? (
          <div className="ch-muted-notice" role="status">
            {t.classes.chat.archivedBanner}
          </div>
        ) : removedNotice ? (
          <div className="ch-muted-notice" role="status">
            {t.classes.chat.memberRemoved}
          </div>
        ) : !canPost ? (
          <div className="ch-muted-notice" role="status">
            {t.classes.chat.mutedBanner}
          </div>
        ) : (
          <form onSubmit={onComposerSubmit}>
            {replyTo && (
              <div className="ch-reply-draft">
                <span>
                  <strong>{t.classes.chat.replyingTo(replyTo.senderName)}:</strong>{' '}
                  {replyTo.body.slice(0, 120)}
                </span>
                <button
                  type="button"
                  className="ch-btn sec sm"
                  onClick={() => setReplyTo(null)}
                >
                  {t.common.cancel}
                </button>
              </div>
            )}

            {draftFiles.length > 0 && (
              <div className="ch-draft-atts">
                {draftFiles.map((file, idx) => (
                  <span key={`${file.name}-${idx}`} className="ch-draft-att-pill">
                    <span>
                      {file.name} ({formatBytes(file.size)})
                    </span>
                    <button
                      type="button"
                      className="ch-draft-att-rm"
                      aria-label={t.classes.chat.delete}
                      onClick={() =>
                        setDraftFiles((prev) => prev.filter((_, i) => i !== idx))
                      }
                    >
                      ×
                    </button>
                  </span>
                ))}
              </div>
            )}

            {composerError && (
              <div className="ch-composer-err" role="alert">
                {composerError}
              </div>
            )}

            <div className="ch-composer-box">
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept={ALLOWED_FILE_ACCEPT}
                hidden
                onChange={onPickFiles}
              />
              {!isAiView && (
                <button
                  type="button"
                  className="ch-composer-tool"
                  disabled={uploadingFiles || draftFiles.length >= MAX_CHAT_ATTACHMENTS}
                  onClick={() => fileInputRef.current?.click()}
                >
                  {uploadingFiles
                    ? t.classes.chat.attachUploading
                    : `${t.classes.chat.attachBtn}${
                        draftFiles.length > 0 ? ` (${draftFiles.length}/${MAX_CHAT_ATTACHMENTS})` : ''
                      }`}
                </button>
              )}

              <input
                ref={inputRef}
                type="text"
                value={draft}
                onChange={(e) => onDraftChange(e.target.value)}
                onKeyDown={onComposerKeyDown}
                maxLength={4000}
                placeholder={
                  isAiView
                    ? t.classes.chat.composerAiPlaceholder
                    : t.classes.chat.composerPlaceholder
                }
                aria-label={
                  isAiView
                    ? t.classes.chat.composerAiPlaceholder
                    : t.classes.chat.composerPlaceholder
                }
              />

              {!isAiView && (
                <button
                  type="button"
                  className="ch-composer-ai"
                  disabled={uploadingFiles}
                  onClick={onAskAiClick}
                >
                  {t.classes.chat.askAiBtn}
                </button>
              )}

              <button
                type="submit"
                className="ch-composer-send"
                disabled={uploadingFiles || (!draft.trim() && draftFiles.length === 0)}
              >
                {t.classes.chat.sendBtn}
              </button>
            </div>
            <p className="ch-composer-hint">{t.classes.chat.composerHint}</p>
          </form>
        )}
      </div>

      {/* Inline Attachment Preview Modal (Image Lightbox, PDF Viewer, MP3 Audio Player) */}
      {preview && (
        <div
          className="ch-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label={preview.att.filename}
          onClick={(e) => {
            if (e.target === e.currentTarget) setPreview(null);
          }}
        >
          <div className="ch-modal">
            <div className="ch-modal-head">
              <strong>{preview.att.filename}</strong>
              <div className="ch-modal-actions">
                {preview.url && (
                  <a
                    className="ch-btn sec sm"
                    href={preview.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    download={preview.att.filename}
                  >
                    {t.classes.openInNewTab}
                  </a>
                )}
                <button
                  type="button"
                  className="ch-btn red sm"
                  onClick={() => setPreview(null)}
                >
                  {t.classes.previewClose}
                </button>
              </div>
            </div>
            <div className="ch-modal-body">
              {preview.loading && <Loading />}
              {preview.error != null && <ErrorAlert error={preview.error} />}
              {preview.url && preview.kind === 'image' && (
                <img className="ch-modal-img" src={preview.url} alt={preview.att.filename} />
              )}
              {preview.url && preview.kind === 'pdf' && (
                <iframe
                  className="ch-modal-pdf"
                  src={preview.url}
                  title={preview.att.filename}
                />
              )}
              {preview.url && preview.kind === 'audio' && (
                <div className="ch-modal-audio">
                  <strong>{preview.att.filename}</strong>
                  <audio controls autoPlay src={preview.url} />
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {dialog}
    </div>
  );
}
