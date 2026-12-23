// Run: npm test -w @npa/web (Node strips the types from clip.ts).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { clip } from './clip.ts';

test('an emoji on the 1000 boundary leaves no lone surrogate', () => {
  const out = clip('a'.repeat(999) + '😀b', 1000);
  assert.equal(out, 'a'.repeat(999) + '😀');
  assert.ok(out.isWellFormed());
});

test('the limit counts code points like Python len(): 1000 emoji are all kept', () => {
  assert.equal(clip('😀'.repeat(1000), 1000), '😀'.repeat(1000));
  assert.equal(clip('😀'.repeat(1001), 1000), '😀'.repeat(1000));
});

test('text of 1000 characters or fewer is unchanged, Vietnamese accents included', () => {
  for (const text of ['Chọn FALSE vì ngược ý', 'Chọn FALSE vì ngược ý'.normalize('NFD'), 'ế'.repeat(1000)]) {
    assert.equal(clip(text, 1000), text);
  }
});

test('empty text stays empty', () => {
  assert.equal(clip('', 1000), '');
});

test('a 40-character session title does not break an emoji', () => {
  assert.equal(clip('ê'.repeat(39) + '🎉 xin chào', 40), 'ê'.repeat(39) + '🎉');
});
