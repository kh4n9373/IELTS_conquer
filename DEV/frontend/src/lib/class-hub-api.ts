import {
  api,
  ApiError,
  type ClassDetail,
  type ClassSummary,
  type ClassTeacher,
  type Invite,
  type StudentPermission,
} from './api';

export type ClassFolder = {
  id: string;
  parentId: string | null;
  name: string;
  depth: number;
  isSystem: boolean;
  systemKey: string | null;
  createdBy: string | null;
  createdAt: string;
};

export type ClassFile = {
  id: string;
  folderId: string | null;
  uploaderId: string | null;
  filename: string;
  mimeType: string;
  sizeBytes: number;
  source: 'library' | 'chat';
  createdAt: string;
};

export type ClassFilesTree = {
  usedBytes: number;
  quotaBytes: number;
  folders: ClassFolder[];
  files: ClassFile[];
};

export type UploadedClassFile = ClassFile & {
  usedBytes: number;
  quotaBytes: number;
};

export const STUDENT_PERMISSIONS: readonly StudentPermission[] = [
  'files.manage',
  'chat.moderate',
  'chat.announce',
  'members.invite',
] as const;

export const classHubApi = {
  listClasses: () => api.get<ClassSummary[]>('/api/classes'),
  createClass: (name: string) => api.post<ClassSummary>('/api/classes', { name }),
  getClass: (id: string) => api.get<ClassDetail>(`/api/classes/${id}`),
  renameClass: (id: string, name: string) => api.patch<ClassSummary>(`/api/classes/${id}`, { name }),
  archiveClass: (id: string) => api.post(`/api/classes/${id}/archive`),

  listTeachers: (classId: string) => api.get<ClassTeacher[]>(`/api/classes/${classId}/teachers`),
  addTeacher: (classId: string, email: string) =>
    api.post<ClassTeacher>(`/api/classes/${classId}/teachers`, { email }),
  removeTeacher: (classId: string, teacherId: string) =>
    api.delete(`/api/classes/${classId}/teachers/${teacherId}`),

  removeStudent: (classId: string, studentId: string) =>
    api.delete(`/api/classes/${classId}/members/${studentId}`),
  updateMemberPermissions: (
    classId: string,
    studentId: string,
    permissions: StudentPermission[],
  ) =>
    api.patch<{ studentId: string; permissions: StudentPermission[] }>(
      `/api/classes/${classId}/members/${studentId}/permissions`,
      { permissions },
    ),

  listInvites: (classId: string) => api.get<Invite[]>(`/api/classes/${classId}/invites`),
  createInvite: (classId: string, expiresInDays = 14) =>
    api.post<Invite>(`/api/classes/${classId}/invites`, { expiresInDays }),
  disableInvite: (inviteId: string) => api.post(`/api/invites/${inviteId}/disable`),

  getFilesTree: (classId: string) => api.get<ClassFilesTree>(`/api/classes/${classId}/files/tree`),
  createFolder: (classId: string, name: string, parentId: string | null) =>
    api.post<ClassFolder>(`/api/classes/${classId}/folders`, { name, parentId }),
  renameFolder: (classId: string, folderId: string, name: string) =>
    api.patch<ClassFolder>(`/api/classes/${classId}/folders/${folderId}`, { name }),
  deleteFolder: (classId: string, folderId: string) =>
    api.delete(`/api/classes/${classId}/folders/${folderId}`),
  uploadFile: async (
    classId: string,
    file: File,
    folderId: string | null,
  ): Promise<UploadedClassFile> => {
    const form = new FormData();
    if (folderId) form.append('folderId', folderId);
    form.append('file', file, file.name);
    const res = await fetch(`/api/classes/${classId}/files`, {
      method: 'POST',
      credentials: 'same-origin',
      body: form,
    });
    const data = await res.json().catch(() => null);
    if (!res.ok) throw new ApiError(res.status, data?.error ?? 'internal_error');
    return data as UploadedClassFile;
  },
  getFileUrl: (classId: string, fileId: string) =>
    api.get<{ url: string; expiresInSeconds: number }>(
      `/api/classes/${classId}/files/${fileId}/url`,
    ),
  deleteFile: (classId: string, fileId: string) =>
    api.delete(`/api/classes/${classId}/files/${fileId}`),
};
