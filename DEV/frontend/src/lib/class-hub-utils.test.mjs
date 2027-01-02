// Run: npm test -w @npa/web
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import {
  classMonogram,
  fileKind,
  folderBreadcrumb,
  formatBytes,
  isExamLockedCode,
  resolveInvitesPanelState,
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

test('classes pages never use bare .exam class (collides with global exam.css overlay)', () => {
  const classesDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../pages/classes');
  const files = fs.readdirSync(classesDir).filter((f) => f.endsWith('.tsx') || f.endsWith('.css'));
  assert.ok(files.length > 0, 'expected files in pages/classes');

  const violations = [];
  for (const file of files) {
    const content = fs.readFileSync(path.join(classesDir, file), 'utf8');
    if (file.endsWith('.css')) {
      for (const m of content.matchAll(/\.exam(?![\w-])/g)) {
        violations.push(`${file}: CSS selector "${m[0]}"`);
      }
    } else {
      for (const m of content.matchAll(/className="([^"]*)"|className=\{`([^`]*)`\}/g)) {
        const val = m[1] ?? m[2] ?? '';
        if (/(?:^|\s)exam(?:\s|$)/.test(val) || /(?:^|\s)\$\{[^}]*\.mode\}(?:\s|$)/.test(val)) {
          violations.push(`${file}: className="${val}"`);
        }
      }
    }
  }
  assert.deepEqual(violations, [], `Bare "exam" class found:\n${violations.join('\n')}`);
});

test('resolveInvitesPanelState: teacher with invites is never loading and hides empty state', () => {
  const invite = { id: 'inv-1', code: 'AB12CD34' };
  const state = resolveInvitesPanelState({
    isTeacher: true,
    clsInvites: [invite],
    queryInvites: undefined,
    queryPending: true, // TanStack Query v5 keeps disabled queries isPending === true
  });
  assert.deepEqual(state, {
    invites: [invite],
    loading: false,
    showEmpty: false,
  });
});

test('resolveInvitesPanelState: teacher with 0 invites shows empty state and is not loading', () => {
  const emptyList = resolveInvitesPanelState({
    isTeacher: true,
    clsInvites: [],
    queryInvites: undefined,
    queryPending: true,
  });
  assert.deepEqual(emptyList, {
    invites: [],
    loading: false,
    showEmpty: true,
  });

  const undefinedList = resolveInvitesPanelState({
    isTeacher: true,
    clsInvites: undefined,
    queryInvites: undefined,
    queryPending: true,
  });
  assert.deepEqual(undefinedList, {
    invites: [],
    loading: false,
    showEmpty: true,
  });
});

test('resolveInvitesPanelState: student with members.invite shows loading until query resolves', () => {
  const pending = resolveInvitesPanelState({
    isTeacher: false,
    clsInvites: undefined,
    queryInvites: undefined,
    queryPending: true,
  });
  assert.deepEqual(pending, {
    invites: [],
    loading: true,
    showEmpty: false,
  });

  const invite = { id: 'inv-2', code: 'XY98ZW76' };
  const loaded = resolveInvitesPanelState({
    isTeacher: false,
    clsInvites: undefined,
    queryInvites: [invite],
    queryPending: false,
  });
  assert.deepEqual(loaded, {
    invites: [invite],
    loading: false,
    showEmpty: false,
  });

  const loadedEmpty = resolveInvitesPanelState({
    isTeacher: false,
    clsInvites: undefined,
    queryInvites: [],
    queryPending: false,
  });
  assert.deepEqual(loadedEmpty, {
    invites: [],
    loading: false,
    showEmpty: true,
  });
});

test('MembersTab wires invites panel loading through resolveInvitesPanelState, not raw invitesQuery.isPending', () => {
  const membersTabPath = path.resolve(
    path.dirname(fileURLToPath(import.meta.url)),
    '../pages/classes/MembersTab.tsx',
  );
  const content = fs.readFileSync(membersTabPath, 'utf8');
  assert.match(content, /resolveInvitesPanelState\(/);
  assert.doesNotMatch(content, /\{!?\s*invitesQuery\.isPending\b/);
});
