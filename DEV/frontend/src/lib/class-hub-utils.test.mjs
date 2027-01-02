// Run: npm test -w @npa/web
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  classMonogram,
  fileKind,
  folderBreadcrumb,
  formatBytes,
  isExamLockedCode,
} from './class-hub-utils.ts';

test('classMonogram builds crisp 2-character initials', () => {
  assert.equal(classMonogram('IELTS 6.5 — K12'), 'I6');
  assert.equal(classMonogram('Reading Intensive'), 'RI');
  assert.equal(classMonogram('Listening'), 'LI');
  assert.equal(classMonogram('   '), 'CL');
});

test('formatBytes formats bytes, KB, MB, and GB cleanly', () => {
  assert.equal(formatBytes(0), '0 B');
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(1536), '1.5 KB');
  assert.equal(formatBytes(120 * 1024 * 1024), '120 MB');
  assert.equal(formatBytes(2 * 1024 * 1024 * 1024), '2 GB');
  assert.equal(formatBytes(1.25 * 1024 * 1024 * 1024), '1.25 GB');
});

test('fileKind classifies images, pdf, audio, docx, and other', () => {
  assert.equal(fileKind('image/png', 'notes.png'), 'image');
  assert.equal(fileKind('image/jpeg', 'photo.jpg'), 'image');
  assert.equal(fileKind('image/webp', 'slide.webp'), 'image');
  assert.equal(fileKind('application/pdf', 'cam18.pdf'), 'pdf');
  assert.equal(fileKind('audio/mpeg', 'track01.mp3'), 'audio');
  assert.equal(
    fileKind('application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'hw.docx'),
    'docx',
  );
  assert.equal(fileKind('application/octet-stream', 'vocab.DOCX'), 'docx');
  assert.equal(fileKind('text/plain', 'readme.txt'), 'other');
});

test('folderBreadcrumb walks parent pointers up to root without infinite loops', () => {
  const folders = [
    { id: 'f1', parentId: null, name: 'Reading', depth: 1, isSystem: false },
    { id: 'f2', parentId: 'f1', name: 'Cam 18', depth: 2, isSystem: false },
    { id: 'f3', parentId: 'f2', name: 'Test 1', depth: 3, isSystem: false },
  ];
  assert.deepEqual(
    folderBreadcrumb(folders, 'f3').map((f) => f.id),
    ['f1', 'f2', 'f3'],
  );
  assert.deepEqual(folderBreadcrumb(folders, null), []);
  assert.deepEqual(folderBreadcrumb(folders, 'missing'), []);
});

test('isExamLockedCode recognizes exam_locked and exam_in_progress', () => {
  assert.equal(isExamLockedCode('exam_locked'), true);
  assert.equal(isExamLockedCode('exam_in_progress'), true);
  assert.equal(isExamLockedCode('forbidden'), false);
});
