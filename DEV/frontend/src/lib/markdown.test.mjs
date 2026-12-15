// Run: npm test -w @npa/web (Node strips the types from markdown.ts).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parseMarkdown } from './markdown.ts';

const t = (text) => [{ text, bold: false }];

test('bold runs inside a line', () => {
  assert.deepEqual(parseMarkdown('Chọn **FALSE** vì ngược ý'), [
    { type: 'p', lines: [[{ text: 'Chọn ', bold: false }, { text: 'FALSE', bold: true }, { text: ' vì ngược ý', bold: false }]] },
  ]);
});

test('single line breaks stay in one paragraph, blank lines split paragraphs', () => {
  assert.deepEqual(parseMarkdown('a\nb\n\nc'), [
    { type: 'p', lines: [t('a'), t('b')] },
    { type: 'p', lines: [t('c')] },
  ]);
});

test('bullet and numbered lists, numbered keeps its start', () => {
  assert.deepEqual(parseMarkdown('Mẹo:\n- một\n* hai\n\n3. ba\n4) bốn'), [
    { type: 'p', lines: [t('Mẹo:')] },
    { type: 'ul', lines: [t('một'), t('hai')] },
    { type: 'ol', start: 3, lines: [t('ba'), t('bốn')] },
  ]);
});

test('headings become a bold line', () => {
  assert.deepEqual(parseMarkdown('## Ý chính'), [{ type: 'p', lines: [[{ text: 'Ý chính', bold: true }]] }]);
});

test('HTML and an unclosed marker stay plain text', () => {
  assert.deepEqual(parseMarkdown('<img src=x onerror=alert(1)> **x'), [{ type: 'p', lines: [t('<img src=x onerror=alert(1)> **x')] }]);
});
