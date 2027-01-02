import { api, ApiError } from './api';
import type { ChatAttachment, ChatMessage } from './class-chat-utils';

export type ChatChannel = {
  id: string;
  classId: string;
  className: string;
  slug: string;
  name: string;
  isDefault: boolean;
  mutedForStudents: boolean;
  lastSeq: number;
  lastReadSeq: number;
  unreadCount: number;
  archived: boolean;
  readOnly: boolean;
};

export type ChatMessagesPage = {
  messages: ChatMessage[];
  hasMore: boolean;
};

export type UploadedChatAttachment = ChatAttachment & {
  id: string;
  folderId: string;
  uploaderId: string;
  source: string;
  createdAt: string;
};

export type ReactionToggleResult = {
  messageId: string;
  channelId: string;
  userId: string;
  emoji: string;
  reacted: boolean;
  reactions: { emoji: string; count: number }[];
};

export const classChatApi = {
  issueWsTicket: () =>
    api.post<{ ticket: string; expiresIn: number }>('/api/class-chat/ws-ticket'),

  listChannels: () =>
    api.get<{ channels: ChatChannel[] }>('/api/class-chat/channels').then((r) => r.channels),

  getPresence: (classId: string) =>
    api
      .get<{ onlineUserIds: string[] }>(`/api/class-chat/classes/${classId}/presence`)
      .then((r) => r.onlineUserIds),

  listMessages: (
    channelId: string,
    opts?: { beforeSeq?: number; afterSeq?: number; limit?: number; q?: string },
  ) => {
    const params = new URLSearchParams();
    if (opts?.beforeSeq !== undefined) params.set('before_seq', String(opts.beforeSeq));
    if (opts?.afterSeq !== undefined) params.set('after_seq', String(opts.afterSeq));
    if (opts?.limit !== undefined) params.set('limit', String(opts.limit));
    if (opts?.q && opts.q.trim()) params.set('q', opts.q.trim());
    const qs = params.toString();
    return api.get<ChatMessagesPage>(
      `/api/class-chat/channels/${channelId}/messages${qs ? `?${qs}` : ''}`,
    );
  },

  markRead: (channelId: string, lastReadSeq: number) =>
    api.post<{
      channelId: string;
      lastReadSeq: number;
      lastSeq: number;
      unreadCount: number;
    }>(`/api/class-chat/channels/${channelId}/read`, { last_read_seq: lastReadSeq }),

  uploadAttachments: async (
    channelId: string,
    files: File[],
  ): Promise<UploadedChatAttachment[]> => {
    const form = new FormData();
    for (const file of files) {
      form.append('files', file, file.name);
    }
    const res = await fetch(`/api/class-chat/channels/${channelId}/attachments`, {
      method: 'POST',
      credentials: 'same-origin',
      body: form,
    });
    const data = await res.json().catch(() => null);
    if (!res.ok) throw new ApiError(res.status, data?.error ?? 'internal_error');
    return (data?.attachments ?? []) as UploadedChatAttachment[];
  },

  editMessage: (messageId: string, body: string) =>
    api.patch<ChatMessage>(`/api/class-chat/messages/${messageId}`, { body }),

  deleteMessage: (messageId: string) => api.delete(`/api/class-chat/messages/${messageId}`),

  togglePin: (messageId: string) =>
    api.post<{ id: string; channelId: string; isPinned: boolean }>(
      `/api/class-chat/messages/${messageId}/pin`,
    ),

  toggleReaction: (messageId: string, emoji: string) =>
    api.post<ReactionToggleResult>(`/api/class-chat/messages/${messageId}/reactions`, { emoji }),

  toggleMute: (channelId: string, mutedForStudents?: boolean) =>
    api.patch<{
      id: string;
      channelId: string;
      classId: string;
      mutedForStudents: boolean;
    }>(
      `/api/class-chat/channels/${channelId}/mute`,
      mutedForStudents === undefined ? {} : { muted_for_students: mutedForStudents },
    ),
};
