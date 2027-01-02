import { ApiError } from './api';
import { classChatApi } from './class-chat-api';
import {
  EXAM_LOCKED_CLOSE_CODE,
  reconnectDelayMs,
  type ChatMessage,
} from './class-chat-utils';
import { isExamLockedCode } from './class-hub-utils';

export type ChatWsStatus =
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'exam_locked'
  | 'disconnected';

export type ChatWsEvent =
  | { type: 'connected'; userId: string; isReconnect: boolean }
  | { type: 'typing'; channelId: string; userId: string; isTyping: boolean }
  | {
      type: 'message.ack';
      clientMsgId: string;
      messageId: string;
      channelId: string;
      seq: number;
    }
  | { type: 'message.created'; channelId: string; streamId?: string; message: ChatMessage }
  | { type: 'message.updated'; channelId: string; message: ChatMessage }
  | { type: 'message.deleted'; channelId: string; messageId: string; deletedAt: string }
  | { type: 'message.pinned'; channelId: string; messageId: string; isPinned: boolean }
  | {
      type: 'reaction.updated';
      channelId: string;
      messageId: string;
      userId: string;
      emoji: string;
      reacted: boolean;
      reactions: { emoji: string; count: number }[];
    }
  | { type: 'channel.muted'; channelId: string; classId: string; mutedForStudents: boolean }
  | { type: 'channel_removed'; classId: string; channelIds: string[] }
  | { type: 'class_archived'; classId: string; readOnly: boolean }
  | { type: 'ai.thinking'; channelId: string; streamId: string; replyToId?: string }
  | { type: 'ai.chunk'; channelId: string; streamId: string; delta: string }
  | {
      type: 'ai.error';
      channelId: string;
      streamId?: string;
      replyToId?: string;
      code: string;
      message?: string;
    }
  | { type: 'error'; code: string; clientMsgId?: string | null; message?: string };

const HEARTBEAT_MS = 30_000;

export class ClassChatWsClient {
  private ws: WebSocket | null = null;
  private status: ChatWsStatus = 'disconnected';
  private closedByCaller = false;
  private attempt = 0;
  private connectedCount = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  private statusListeners = new Set<(status: ChatWsStatus) => void>();
  private eventListeners = new Set<(event: ChatWsEvent) => void>();

  onStatus(fn: (status: ChatWsStatus) => void): () => void {
    this.statusListeners.add(fn);
    fn(this.status);
    return () => this.statusListeners.delete(fn);
  }

  onEvent(fn: (event: ChatWsEvent) => void): () => void {
    this.eventListeners.add(fn);
    return () => this.eventListeners.delete(fn);
  }

  private setStatus(next: ChatWsStatus) {
    if (this.status === next) return;
    this.status = next;
    for (const fn of this.statusListeners) fn(next);
  }

  private emit(event: ChatWsEvent) {
    for (const fn of this.eventListeners) fn(event);
  }

  connect() {
    this.closedByCaller = false;
    this.attempt = 0;
    void this.openSocket();
  }

  disconnect() {
    this.closedByCaller = true;
    this.clearTimers();
    if (this.ws) {
      try {
        this.ws.close(1000);
      } catch {
        // Ignore close errors on already-closed sockets.
      }
      this.ws = null;
    }
    this.setStatus('disconnected');
  }

  sendMessage(payload: {
    channelId: string;
    clientMsgId: string;
    body: string;
    replyToId?: string | null;
    attachmentIds?: string[];
    askAi?: boolean;
  }): boolean {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return false;
    this.ws.send(
      JSON.stringify({
        type: 'message.send',
        channelId: payload.channelId,
        clientMsgId: payload.clientMsgId,
        body: payload.body,
        replyToId: payload.replyToId ?? null,
        attachmentIds: payload.attachmentIds ?? [],
        askAi: Boolean(payload.askAi),
      }),
    );
    return true;
  }

  sendTyping(channelId: string, isTyping: boolean) {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    this.ws.send(JSON.stringify({ type: 'typing', channelId, isTyping }));
  }

  private clearTimers() {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.heartbeatTimer !== null) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  private scheduleReconnect() {
    if (this.closedByCaller || this.status === 'exam_locked') return;
    this.clearTimers();
    this.setStatus('reconnecting');
    const delay = reconnectDelayMs(this.attempt);
    this.attempt += 1;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      void this.openSocket();
    }, delay);
  }

  private startHeartbeat() {
    if (this.heartbeatTimer !== null) clearInterval(this.heartbeatTimer);
    this.heartbeatTimer = setInterval(() => {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify({ type: 'ping' }));
      }
    }, HEARTBEAT_MS);
  }

  private async openSocket() {
    if (this.closedByCaller) return;
    this.setStatus(this.connectedCount > 0 ? 'reconnecting' : 'connecting');

    let ticket: string;
    try {
      const res = await classChatApi.issueWsTicket();
      ticket = res.ticket;
    } catch (err) {
      if (this.closedByCaller) return;
      if (err instanceof ApiError) {
        if (isExamLockedCode(err.code)) {
          this.clearTimers();
          this.setStatus('exam_locked');
          return;
        }
        if (err.status === 401 || err.code === 'unauthenticated') {
          this.clearTimers();
          this.setStatus('disconnected');
          return;
        }
      }
      this.scheduleReconnect();
      return;
    }

    if (this.closedByCaller) return;
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${protocol}//${window.location.host}/api/class-chat/ws?ticket=${encodeURIComponent(ticket)}`;
    const ws = new WebSocket(wsUrl);
    this.ws = ws;

    ws.onopen = () => {
      if (this.ws !== ws) return;
      this.attempt = 0;
      this.startHeartbeat();
    };

    ws.onmessage = (evt) => {
      if (this.ws !== ws) return;
      let data: Record<string, unknown>;
      try {
        data = JSON.parse(String(evt.data)) as Record<string, unknown>;
      } catch {
        return;
      }
      const kind = data.type;
      if (kind === 'connected') {
        const isReconnect = this.connectedCount > 0;
        this.connectedCount += 1;
        this.setStatus('connected');
        this.emit({
          type: 'connected',
          userId: String(data.userId ?? ''),
          isReconnect,
        });
      } else if (kind && kind !== 'pong') {
        this.emit(data as ChatWsEvent);
      }
    };

    ws.onclose = (evt) => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.clearTimers();
      if (this.closedByCaller) {
        this.setStatus('disconnected');
        return;
      }
      if (evt.code === EXAM_LOCKED_CLOSE_CODE) {
        this.setStatus('exam_locked');
        return;
      }
      this.scheduleReconnect();
    };

    ws.onerror = () => {
      // onclose will handle reconnect or exam lock.
    };
  }
}
