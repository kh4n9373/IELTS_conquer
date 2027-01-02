// Run: npm test -w @npa/web
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  mergeChatMessages,
  parseChatMarkdown,
  reconcileAck,
  reconnectDelayMs,
  unreadByClass,
} from './class-chat-utils.ts';

test('parseChatMarkdown parses bold, italic, inline code, mentions, and safe http(s) links', () => {
  const blocks = parseChatMarkdown(
    'Chào @AI xem **câu 12**, *lưu ý* `TRUE` tại https://panxg.io.vn/docs và [tài liệu](https://example.com/a)',
  );
  assert.equal(blocks.length, 1);
  assert.equal(blocks[0].type, 'p');
  const tokens = blocks[0].lines[0];
  assert.ok(tokens.some((t) => t.kind === 'mention' && t.text === '@AI'));
  assert.ok(tokens.some((t) => t.kind === 'bold' && t.text === 'câu 12'));
  assert.ok(tokens.some((t) => t.kind === 'italic' && t.text === 'lưu ý'));
  assert.ok(tokens.some((t) => t.kind === 'code' && t.text === 'TRUE'));
  assert.ok(tokens.some((t) => t.kind === 'link' && t.href === 'https://panxg.io.vn/docs'));
  assert.ok(tokens.some((t) => t.kind === 'link' && t.text === 'tài liệu' && t.href === 'https://example.com/a'));
});

test('parseChatMarkdown never parses raw HTML or javascript: links', () => {
  const xss = '<script>alert(1)</script> <img src=x onerror=alert(2)> [click](javascript:alert(3)) [ok](data:text/html,hi)';
  const blocks = parseChatMarkdown(xss);
  assert.equal(blocks.length, 1);
  const tokens = blocks[0].lines[0];
  // Every token must be plain text, never a link with javascript:/data:
  assert.equal(tokens.some((t) => t.kind === 'link'), false);
  const joined = tokens.map((t) => t.text).join('');
  assert.equal(joined, xss);
});

test('parseChatMarkdown supports bullet and numbered lists', () => {
  const blocks = parseChatMarkdown('Gợi ý:\n- bước 1\n- bước 2\n\n2. kiểm tra lại');
  assert.equal(blocks.length, 3);
  assert.equal(blocks[0].type, 'p');
  assert.equal(blocks[1].type, 'ul');
  assert.equal(blocks[1].lines.length, 2);
  assert.equal(blocks[2].type, 'ol');
  assert.equal(blocks[2].start, 2);
});

test('reconnectDelayMs grows exponentially 1s -> 2s -> 4s -> max 30s with bounded jitter', () => {
  const noJitter = () => 0;
  assert.equal(reconnectDelayMs(0, noJitter), 1000);
  assert.equal(reconnectDelayMs(1, noJitter), 2000);
  assert.equal(reconnectDelayMs(2, noJitter), 4000);
  assert.equal(reconnectDelayMs(3, noJitter), 8000);
  assert.equal(reconnectDelayMs(4, noJitter), 16000);
  assert.equal(reconnectDelayMs(5, noJitter), 30000);
  assert.equal(reconnectDelayMs(10, noJitter), 30000);

  const maxJitter = () => 0.999;
  const d0 = reconnectDelayMs(0, maxJitter);
  assert.ok(d0 >= 1000 && d0 <= 1250);
  assert.ok(reconnectDelayMs(10, maxJitter) <= 30000);
});

test('mergeChatMessages deduplicates by id and clientMsgId and orders by seq', () => {
  const pending = {
    id: 'local-1',
    channelId: 'ch-1',
    senderId: 'u-1',
    senderKind: 'user',
    senderName: 'An',
    senderRole: 'student',
    clientMsgId: 'cid-1',
    seq: null,
    body: 'Hello',
    replyToId: null,
    replyTo: null,
    isPinned: false,
    editedAt: null,
    deletedAt: null,
    createdAt: '2027-01-02T01:00:00Z',
    attachments: [],
    reactions: [],
    status: 'pending',
  };
  const persisted = {
    ...pending,
    id: 'srv-1',
    seq: 5,
    status: 'sent',
  };
  const older = {
    ...persisted,
    id: 'srv-0',
    clientMsgId: 'cid-0',
    seq: 3,
    body: 'Older',
  };

  // Incoming persisted message replaces pending message with same clientMsgId
  const afterCreated = mergeChatMessages([pending], [persisted]);
  assert.equal(afterCreated.length, 1);
  assert.equal(afterCreated[0].id, 'srv-1');
  assert.equal(afterCreated[0].seq, 5);
  assert.equal(afterCreated[0].status, 'sent');

  // Prepending older page + duplicate of srv-1 keeps order and dedupes
  const afterOlder = mergeChatMessages(afterCreated, [older, persisted]);
  assert.deepEqual(
    afterOlder.map((m) => m.seq),
    [3, 5],
  );
});

test('reconcileAck settles pending message by clientMsgId without duplicating', () => {
  const pending = {
    id: 'local-2',
    channelId: 'ch-1',
    senderId: 'u-1',
    senderKind: 'user',
    senderName: 'An',
    senderRole: 'student',
    clientMsgId: 'cid-2',
    seq: null,
    body: 'Test',
    replyToId: null,
    replyTo: null,
    isPinned: false,
    editedAt: null,
    deletedAt: null,
    createdAt: '2027-01-02T01:00:00Z',
    attachments: [],
    reactions: [],
    status: 'pending',
  };
  const settled = reconcileAck([pending], {
    clientMsgId: 'cid-2',
    messageId: 'srv-2',
    seq: 9,
  });
  assert.equal(settled.length, 1);
  assert.equal(settled[0].id, 'srv-2');
  assert.equal(settled[0].seq, 9);
  assert.equal(settled[0].status, 'sent');
});

test('unreadByClass sums unread counts per classId', () => {
  const counts = unreadByClass([
    { classId: 'c1', unreadCount: 2 },
    { classId: 'c1', unreadCount: 3 },
    { classId: 'c2', unreadCount: 0 },
  ]);
  assert.deepEqual(counts, { c1: 5, c2: 0 });
});
