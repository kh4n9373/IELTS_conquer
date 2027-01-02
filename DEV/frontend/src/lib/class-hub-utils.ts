/** Pure helpers for the Class Hub UI (monograms, file sizing, folder breadcrumbs, file kinds). */

const TILE_COLORS = ['#e30b1c', '#0c0c0d', '#1f1f24', '#9b0e19'] as const;

export const MAX_CLASS_FILE_BYTES = 25 * 1024 * 1024;
export const MAX_FOLDER_DEPTH = 3;
export const ALLOWED_FILE_ACCEPT =
  '.png,.jpg,.jpeg,.webp,.pdf,.mp3,.docx,image/png,image/jpeg,image/webp,application/pdf,audio/mpeg,application/vnd.openxmlformats-officedocument.wordprocessingml.document';

export function classMonogram(name: string): string {
  const words = name
    .trim()
    .split(/\s+/)
    .map((w) => w.replace(/^[^\p{L}\p{N}]+/u, ''))
    .filter(Boolean);
  if (words.length === 0) return 'CL';
  const first = words[0];
  const second = words[1];
  if (!first) return 'CL';
  if (!second) return first.slice(0, 2).toUpperCase();
  return `${first.charAt(0)}${second.charAt(0)}`.toUpperCase();
}

export function classTileColor(id: string): string {
  let hash = 0;
  for (let i = 0; i < id.length; i++) {
    hash = (hash * 31 + id.charCodeAt(i)) >>> 0;
  }
  return TILE_COLORS[hash % TILE_COLORS.length] ?? TILE_COLORS[0];
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit++;
  }
  if (unit === 0) return `${Math.round(value)} B`;
  const rounded = Number(value.toFixed(unit >= 3 ? 2 : 1));
  return `${rounded} ${units[unit]}`;
}

export type FileKind = 'image' | 'pdf' | 'audio' | 'docx' | 'other';

export function fileKind(mimeType: string, filename: string): FileKind {
  const mime = mimeType.toLowerCase();
  const ext = filename.toLowerCase().split('.').pop() ?? '';
  if (mime === 'image/png' || mime === 'image/jpeg' || mime === 'image/webp' || ['png', 'jpg', 'jpeg', 'webp'].includes(ext)) {
    return 'image';
  }
  if (mime === 'application/pdf' || ext === 'pdf') return 'pdf';
  if (mime === 'audio/mpeg' || mime === 'audio/mp3' || ext === 'mp3') return 'audio';
  if (
    mime === 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' ||
    ext === 'docx'
  ) {
    return 'docx';
  }
  return 'other';
}

export type FolderNode = {
  id: string;
  parentId: string | null;
  name: string;
  depth: number;
  isSystem: boolean;
};

export function folderBreadcrumb<T extends FolderNode>(folders: T[], currentId: string | null): T[] {
  if (!currentId) return [];
  const byId = new Map(folders.map((f) => [f.id, f]));
  const chain: T[] = [];
  const seen = new Set<string>();
  let cursor: string | null = currentId;
  while (cursor && !seen.has(cursor)) {
    seen.add(cursor);
    const node = byId.get(cursor);
    if (!node) break;
    chain.unshift(node);
    cursor = node.parentId;
  }
  return chain;
}

export function isExamLockedCode(code: string | undefined): boolean {
  return code === 'exam_locked' || code === 'exam_in_progress';
}

export function resolveInvitesPanelState<T>(params: {
  isTeacher: boolean;
  clsInvites: T[] | undefined;
  queryInvites: T[] | undefined;
  queryPending: boolean;
}): { invites: T[]; loading: boolean; showEmpty: boolean } {
  const invites = params.isTeacher ? (params.clsInvites ?? []) : (params.queryInvites ?? []);
  // TanStack Query v5 keeps disabled queries (teacher path) in isPending === true.
  const loading = !params.isTeacher && params.queryPending;
  return {
    invites,
    loading,
    showEmpty: !loading && invites.length === 0,
  };
}
