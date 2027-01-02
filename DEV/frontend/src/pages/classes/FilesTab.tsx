import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState, type ChangeEvent, type FormEvent } from 'react';
import { Empty, ErrorAlert, Icon, Loading, useConfirm } from '../../components/ui';
import { ApiError, type ClassDetail, type ClassTeacher, type Me } from '../../lib/api';
import { classHubApi, type ClassFile, type ClassFolder } from '../../lib/class-hub-api';
import {
  ALLOWED_FILE_ACCEPT,
  fileKind,
  folderBreadcrumb,
  formatBytes,
  isExamLockedCode,
  MAX_CLASS_FILE_BYTES,
  MAX_FOLDER_DEPTH,
  type FileKind,
} from '../../lib/class-hub-utils';
import { useI18n } from '../../lib/i18n';

type PreviewState = {
  file: ClassFile;
  kind: FileKind;
  url: string | null;
  loading: boolean;
  error: unknown;
};

export function FilesTab({
  cls,
  me,
  teachers,
  onGoAssignments,
}: {
  cls: ClassDetail;
  me: Me;
  teachers: ClassTeacher[];
  onGoAssignments: () => void;
}) {
  const { t, formatDate } = useI18n();
  const client = useQueryClient();
  const { ask, dialog } = useConfirm();
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [currentFolderId, setCurrentFolderId] = useState<string | null>(null);
  const [view, setView] = useState<'list' | 'grid'>('list');
  const [search, setSearch] = useState('');
  const [newFolderOpen, setNewFolderOpen] = useState(false);
  const [newFolderName, setNewFolderName] = useState('');
  const [renamingFolder, setRenamingFolder] = useState<ClassFolder | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [clientError, setClientError] = useState<string | null>(null);
  const [preview, setPreview] = useState<PreviewState | null>(null);

  useEffect(() => {
    setCurrentFolderId(null);
    setSearch('');
    setNewFolderOpen(false);
    setRenamingFolder(null);
    setClientError(null);
    setPreview(null);
  }, [cls.id]);

  const tree = useQuery({
    queryKey: ['class-files', cls.id],
    queryFn: () => classHubApi.getFilesTree(cls.id),
  });

  const refreshFiles = () => client.invalidateQueries({ queryKey: ['class-files', cls.id] });

  const createFolderMut = useMutation({
    mutationFn: (name: string) => classHubApi.createFolder(cls.id, name, currentFolderId),
    onSuccess: () => {
      refreshFiles();
      setNewFolderName('');
      setNewFolderOpen(false);
    },
  });

  const renameFolderMut = useMutation({
    mutationFn: ({ folderId, name }: { folderId: string; name: string }) =>
      classHubApi.renameFolder(cls.id, folderId, name),
    onSuccess: () => {
      refreshFiles();
      setRenamingFolder(null);
      setRenameValue('');
    },
  });

  const deleteFolderMut = useMutation({
    mutationFn: (folderId: string) => classHubApi.deleteFolder(cls.id, folderId),
    onSuccess: (_, folderId) => {
      if (currentFolderId === folderId) setCurrentFolderId(null);
      refreshFiles();
    },
  });

  const uploadMut = useMutation({
    mutationFn: (file: File) => classHubApi.uploadFile(cls.id, file, currentFolderId),
    onSuccess: () => {
      setClientError(null);
      refreshFiles();
    },
  });

  const deleteFileMut = useMutation({
    mutationFn: (fileId: string) => classHubApi.deleteFile(cls.id, fileId),
    onSuccess: () => refreshFiles(),
  });

  const uploaderNames = useMemo(() => {
    const map = new Map<string, string>();
    map.set(me.id, me.displayName);
    for (const teacher of teachers) map.set(teacher.id, teacher.displayName);
    for (const m of cls.members ?? []) map.set(m.id, m.displayName);
    return map;
  }, [me.id, me.displayName, teachers, cls.members]);

  // Close preview on Escape
  useEffect(() => {
    if (!preview) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPreview(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [preview]);

  const isArchived = cls.status === 'archived';
  const canManage =
    !isArchived &&
    (me.role === 'teacher' || (cls.myPermissions ?? []).includes('files.manage'));

  const isExamLocked =
    tree.isError && tree.error instanceof ApiError && isExamLockedCode(tree.error.code);

  if (tree.isPending) {
    return (
      <div className="ch-scroll">
        <Loading />
      </div>
    );
  }

  if (isExamLocked) {
    return (
      <div className="ch-lock-wrap">
        <div className="ch-lock-card" role="alert">
          <span className="ch-lock-badge">
            <i aria-hidden="true" />
            <span>{t.classes.examLockBadge}</span>
          </span>
          <h3>{t.classes.examLockTitle}</h3>
          <p>{t.classes.examLockBody}</p>
          <div>
            <button type="button" className="ch-btn red" onClick={onGoAssignments}>
              {t.classes.examLockAction}
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (tree.isError) {
    return (
      <div className="ch-scroll">
        <ErrorAlert error={tree.error} />
      </div>
    );
  }

  const { usedBytes, quotaBytes, folders, files } = tree.data;
  const crumbs = folderBreadcrumb(folders, currentFolderId);
  const currentFolder = crumbs[crumbs.length - 1] ?? null;
  const currentDepth = currentFolder?.depth ?? 0;
  const inSystemFolder = crumbs.some((f) => f.isSystem);
  const canCreateSubfolder = canManage && !inSystemFolder && currentDepth < MAX_FOLDER_DEPTH;
  const canUploadHere = canManage && !inSystemFolder;

  const query = search.trim().toLowerCase();
  const visibleFolders = folders.filter((f) => {
    if (query) return f.name.toLowerCase().includes(query);
    return f.parentId === currentFolderId;
  });
  const visibleFiles = files.filter((f) => {
    if (query) return f.filename.toLowerCase().includes(query);
    return f.folderId === currentFolderId;
  });

  const quotaPct = quotaBytes > 0 ? Math.min(100, Math.round((usedBytes / quotaBytes) * 100)) : 0;

  const handleFilePick = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setClientError(null);
    if (file.size > MAX_CLASS_FILE_BYTES) {
      setClientError(t.classes.fileTooLarge25);
      return;
    }
    uploadMut.mutate(file);
  };

  const handleCreateFolder = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = newFolderName.trim();
    if (!trimmed) return;
    createFolderMut.mutate(trimmed);
  };

  const handleRenameFolder = (e: FormEvent) => {
    e.preventDefault();
    if (!renamingFolder) return;
    const trimmed = renameValue.trim();
    if (!trimmed) return;
    renameFolderMut.mutate({ folderId: renamingFolder.id, name: trimmed });
  };

  const openFile = async (file: ClassFile, forceDownload = false) => {
    const kind = fileKind(file.mimeType, file.filename);
    if (forceDownload || kind === 'docx' || kind === 'other') {
      try {
        const { url } = await classHubApi.getFileUrl(cls.id, file.id);
        const a = document.createElement('a');
        a.href = url;
        a.download = file.filename;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        document.body.appendChild(a);
        a.click();
        a.remove();
      } catch (err) {
        setPreview({ file, kind, url: null, loading: false, error: err });
      }
      return;
    }

    setPreview({ file, kind, url: null, loading: true, error: null });
    try {
      const { url } = await classHubApi.getFileUrl(cls.id, file.id);
      setPreview({ file, kind, url, loading: false, error: null });
    } catch (err) {
      setPreview({ file, kind, url: null, loading: false, error: err });
    }
  };

  const badgeLabel = (kind: FileKind) => {
    switch (kind) {
      case 'image':
        return 'IMG';
      case 'pdf':
        return 'PDF';
      case 'audio':
        return 'MP3';
      case 'docx':
        return 'DOC';
      default:
        return 'FILE';
    }
  };

  const mutationError =
    createFolderMut.error ??
    renameFolderMut.error ??
    deleteFolderMut.error ??
    uploadMut.error ??
    deleteFileMut.error;

  const isEmpty = visibleFolders.length === 0 && visibleFiles.length === 0;

  return (
    <div className="ch-scroll">
      {isArchived && (
        <p className="notice" role="status">
          <Icon name="archive" size={16} />
          <span>{t.classes.archivedFilesNotice}</span>
        </p>
      )}

      {/* SharePoint / OneDrive Command Bar */}
      <div className="ch-sp-bar">
        <div className="ch-sp-left">
          {canCreateSubfolder && (
            <button
              type="button"
              className="ch-btn"
              onClick={() => {
                setNewFolderOpen((v) => !v);
                setRenamingFolder(null);
              }}
            >
              <Icon name="plus" size={15} />
              <span>{t.classes.newFolder}</span>
            </button>
          )}
          {canUploadHere && (
            <>
              <input
                ref={fileInputRef}
                type="file"
                accept={ALLOWED_FILE_ACCEPT}
                hidden
                onChange={handleFilePick}
              />
              <button
                type="button"
                className="ch-btn red"
                disabled={uploadMut.isPending}
                onClick={() => fileInputRef.current?.click()}
              >
                <span>{uploadMut.isPending ? t.classes.uploading : t.classes.uploadFile}</span>
              </button>
            </>
          )}
          {canManage && !inSystemFolder && currentDepth >= MAX_FOLDER_DEPTH && (
            <span className="muted">{t.classes.maxDepthHint}</span>
          )}
        </div>

        <div className="ch-sp-right">
          <label className="ch-search-box">
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={t.classes.searchFiles}
              aria-label={t.classes.searchFiles}
            />
          </label>
          <div className="ch-view-toggle" role="group">
            <button
              type="button"
              className={view === 'list' ? 'active' : undefined}
              onClick={() => setView('list')}
            >
              {t.classes.viewList}
            </button>
            <button
              type="button"
              className={view === 'grid' ? 'active' : undefined}
              onClick={() => setView('grid')}
            >
              {t.classes.viewGrid}
            </button>
          </div>
          <div className="ch-quota" title={t.classes.storageUsed(formatBytes(usedBytes), formatBytes(quotaBytes))}>
            <div className="ch-quota-bar" aria-hidden="true">
              <div className="ch-quota-fill" style={{ width: `${quotaPct}%` }} />
            </div>
            <span>{t.classes.storageUsed(formatBytes(usedBytes), formatBytes(quotaBytes))}</span>
          </div>
        </div>
      </div>

      {clientError && (
        <p className="alert" role="alert">
          <Icon name="close" size={16} />
          <span>{clientError}</span>
        </p>
      )}
      <ErrorAlert error={mutationError} />

      {/* Inline New Folder Form */}
      {newFolderOpen && canCreateSubfolder && (
        <form className="ch-inline-form" onSubmit={handleCreateFolder}>
          <input
            type="text"
            value={newFolderName}
            onChange={(e) => setNewFolderName(e.target.value)}
            placeholder={t.classes.folderNamePlaceholder}
            aria-label={t.classes.folderNamePrompt}
            maxLength={120}
            required
            autoFocus
          />
          <button type="submit" className="ch-btn red sm" disabled={createFolderMut.isPending}>
            {t.common.save}
          </button>
          <button
            type="button"
            className="ch-btn sec sm"
            onClick={() => {
              setNewFolderOpen(false);
              setNewFolderName('');
            }}
          >
            {t.common.cancel}
          </button>
        </form>
      )}

      {/* Inline Rename Folder Form */}
      {renamingFolder && canManage && (
        <form className="ch-inline-form" onSubmit={handleRenameFolder}>
          <input
            type="text"
            value={renameValue}
            onChange={(e) => setRenameValue(e.target.value)}
            aria-label={t.classes.renameFolderPrompt}
            maxLength={120}
            required
            autoFocus
          />
          <button type="submit" className="ch-btn red sm" disabled={renameFolderMut.isPending}>
            {t.common.save}
          </button>
          <button
            type="button"
            className="ch-btn sec sm"
            onClick={() => {
              setRenamingFolder(null);
              setRenameValue('');
            }}
          >
            {t.common.cancel}
          </button>
        </form>
      )}

      {/* Breadcrumb Bar */}
      <div className="ch-crumb-bar">
        <nav className="ch-crumbs" aria-label={t.classes.filesRoot}>
          <button
            type="button"
            className={`ch-crumb-btn${currentFolderId === null ? ' now' : ''}`}
            onClick={() => setCurrentFolderId(null)}
          >
            {t.classes.filesRoot}
          </button>
          {crumbs.map((folder, idx) => (
            <span key={folder.id} className="ch-crumbs">
              <span aria-hidden="true">/</span>
              <button
                type="button"
                className={`ch-crumb-btn${idx === crumbs.length - 1 ? ' now' : ''}`}
                onClick={() => setCurrentFolderId(folder.id)}
              >
                {folder.name}
              </button>
            </span>
          ))}
        </nav>
        {inSystemFolder && <span className="ch-ro-tag">{t.classes.readOnlyTag}</span>}
      </div>

      {/* Empty State */}
      {isEmpty && (
        <Empty title={t.classes.emptyFolderTitle}>
          {canManage && !inSystemFolder ? t.classes.emptyFolderBody : t.classes.emptyFolderStudentBody}
        </Empty>
      )}

      {/* List View (SharePoint Table) */}
      {!isEmpty && view === 'list' && (
        <div className="ch-table-wrap">
          <table className="ch-table">
            <thead>
              <tr>
                <th>{t.classes.colName}</th>
                <th>{t.classes.colModified}</th>
                <th>{t.classes.colUploader}</th>
                <th>{t.classes.colSize}</th>
                <th style={{ textAlign: 'right' }}>{t.classes.colActions}</th>
              </tr>
            </thead>
            <tbody>
              {visibleFolders.map((folder) => (
                <tr key={folder.id} className={folder.isSystem ? 'sys-row' : undefined}>
                  <td>
                    <div className="ch-name-cell">
                      <span className={`ch-folder-ic${folder.isSystem ? ' sys' : ''}`} aria-hidden="true">
                        DIR
                      </span>
                      <button
                        type="button"
                        className="ch-name-btn"
                        onClick={() => setCurrentFolderId(folder.id)}
                      >
                        <span>{folder.name}</span>
                        {folder.isSystem && <span className="ch-ro-tag">{t.classes.readOnlyTag}</span>}
                      </button>
                    </div>
                  </td>
                  <td className="ch-muted-cell">{formatDate(folder.createdAt)}</td>
                  <td className="ch-muted-cell">
                    {folder.createdBy ? uploaderNames.get(folder.createdBy) ?? t.classes.uploaderFallback : '—'}
                  </td>
                  <td className="ch-muted-cell">—</td>
                  <td>
                    <div className="ch-acts">
                      {canManage && !folder.isSystem && (
                        <>
                          <button
                            type="button"
                            className="ch-btn sec sm"
                            onClick={() => {
                              setRenamingFolder(folder);
                              setRenameValue(folder.name);
                              setNewFolderOpen(false);
                            }}
                          >
                            {t.classes.rename}
                          </button>
                          <button
                            type="button"
                            className="ch-btn danger sm"
                            disabled={deleteFolderMut.isPending}
                            onClick={() =>
                              ask({
                                title: t.classes.deleteFolderAsk(folder.name),
                                body: t.classes.deleteFolderBody,
                                action: t.classes.deleteItem,
                                run: () => deleteFolderMut.mutate(folder.id),
                              })
                            }
                          >
                            {t.classes.deleteItem}
                          </button>
                        </>
                      )}
                    </div>
                  </td>
                </tr>
              ))}

              {visibleFiles.map((file) => {
                const kind = fileKind(file.mimeType, file.filename);
                const isDocx = kind === 'docx' || kind === 'other';
                return (
                  <tr key={file.id}>
                    <td>
                      <div className="ch-name-cell">
                        <span className={`ch-file-badge ${kind}`} aria-hidden="true">
                          {badgeLabel(kind)}
                        </span>
                        <button
                          type="button"
                          className="ch-name-btn"
                          onClick={() => void openFile(file)}
                        >
                          <span>{file.filename}</span>
                        </button>
                      </div>
                    </td>
                    <td className="ch-muted-cell">{formatDate(file.createdAt)}</td>
                    <td className="ch-muted-cell">
                      {file.uploaderId ? uploaderNames.get(file.uploaderId) ?? t.classes.uploaderFallback : '—'}
                    </td>
                    <td className="ch-muted-cell">{formatBytes(file.sizeBytes)}</td>
                    <td>
                      <div className="ch-acts">
                        <button
                          type="button"
                          className="ch-btn sec sm"
                          onClick={() => void openFile(file)}
                        >
                          {isDocx ? t.classes.downloadFile : t.classes.previewOpen}
                        </button>
                        {!isDocx && (
                          <button
                            type="button"
                            className="ch-btn sec sm"
                            onClick={() => void openFile(file, true)}
                          >
                            {t.classes.downloadFile}
                          </button>
                        )}
                        {canManage && file.source !== 'chat' && (
                          <button
                            type="button"
                            className="ch-btn danger sm"
                            disabled={deleteFileMut.isPending}
                            onClick={() =>
                              ask({
                                title: t.classes.deleteFileAsk(file.filename),
                                body: t.classes.deleteFileBody,
                                action: t.classes.deleteItem,
                                run: () => deleteFileMut.mutate(file.id),
                              })
                            }
                          >
                            {t.classes.deleteItem}
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Grid View */}
      {!isEmpty && view === 'grid' && (
        <div className="ch-file-grid">
          {visibleFolders.map((folder) => (
            <div key={folder.id} className={`ch-file-card${folder.isSystem ? ' sys-row' : ''}`}>
              <div className="ch-file-card-top">
                <span className={`ch-folder-ic${folder.isSystem ? ' sys' : ''}`} aria-hidden="true">
                  DIR
                </span>
                {folder.isSystem && <span className="ch-ro-tag">{t.classes.readOnlyTag}</span>}
              </div>
              <button
                type="button"
                className="ch-name-btn"
                onClick={() => setCurrentFolderId(folder.id)}
              >
                {folder.name}
              </button>
              <span className="ch-file-card-meta">{formatDate(folder.createdAt)}</span>
              {canManage && !folder.isSystem && (
                <div className="ch-file-card-foot">
                  <button
                    type="button"
                    className="ch-btn sec sm"
                    onClick={() => {
                      setRenamingFolder(folder);
                      setRenameValue(folder.name);
                    }}
                  >
                    {t.classes.rename}
                  </button>
                  <button
                    type="button"
                    className="ch-btn danger sm"
                    onClick={() =>
                      ask({
                        title: t.classes.deleteFolderAsk(folder.name),
                        body: t.classes.deleteFolderBody,
                        action: t.classes.deleteItem,
                        run: () => deleteFolderMut.mutate(folder.id),
                      })
                    }
                  >
                    {t.classes.deleteItem}
                  </button>
                </div>
              )}
            </div>
          ))}

          {visibleFiles.map((file) => {
            const kind = fileKind(file.mimeType, file.filename);
            const isDocx = kind === 'docx' || kind === 'other';
            return (
              <div key={file.id} className="ch-file-card">
                <div className="ch-file-card-top">
                  <span className={`ch-file-badge ${kind}`} aria-hidden="true">
                    {badgeLabel(kind)}
                  </span>
                  <span className="ch-file-card-meta">{formatBytes(file.sizeBytes)}</span>
                </div>
                <button
                  type="button"
                  className="ch-name-btn"
                  onClick={() => void openFile(file)}
                >
                  {file.filename}
                </button>
                <span className="ch-file-card-meta">{formatDate(file.createdAt)}</span>
                <div className="ch-file-card-foot">
                  <button
                    type="button"
                    className="ch-btn sec sm"
                    onClick={() => void openFile(file)}
                  >
                    {isDocx ? t.classes.downloadFile : t.classes.previewOpen}
                  </button>
                  {canManage && file.source !== 'chat' && (
                    <button
                      type="button"
                      className="ch-btn danger sm"
                      onClick={() =>
                        ask({
                          title: t.classes.deleteFileAsk(file.filename),
                          body: t.classes.deleteFileBody,
                          action: t.classes.deleteItem,
                          run: () => deleteFileMut.mutate(file.id),
                        })
                      }
                    >
                      {t.classes.deleteItem}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Inline Preview Modal (Image Lightbox, PDF Viewer, MP3 Audio Player) */}
      {preview && (
        <div
          className="ch-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label={preview.file.filename}
          onClick={(e) => {
            if (e.target === e.currentTarget) setPreview(null);
          }}
        >
          <div className="ch-modal">
            <div className="ch-modal-head">
              <strong>{preview.file.filename}</strong>
              <div className="ch-modal-actions">
                {preview.url && (
                  <a
                    className="ch-btn sec sm"
                    href={preview.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    download={preview.file.filename}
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
                <img className="ch-modal-img" src={preview.url} alt={preview.file.filename} />
              )}
              {preview.url && preview.kind === 'pdf' && (
                <iframe
                  className="ch-modal-pdf"
                  src={preview.url}
                  title={preview.file.filename}
                />
              )}
              {preview.url && preview.kind === 'audio' && (
                <div className="ch-modal-audio">
                  <strong>{preview.file.filename}</strong>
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
