import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState, type FormEvent } from 'react';
import { Link, useParams, useSearchParams } from 'react-router';
import { useMe } from '../../app/session';
import { ErrorAlert, Icon, Loading, useConfirm } from '../../components/ui';
import { classChatApi } from '../../lib/class-chat-api';
import { unreadByClass } from '../../lib/class-chat-utils';
import { classHubApi } from '../../lib/class-hub-api';
import { classMonogram, classTileColor } from '../../lib/class-hub-utils';
import { useI18n } from '../../lib/i18n';
import { AssignmentsTab } from './AssignmentsTab';
import { ChatTab, type ChatChannelKind } from './ChatTab';
import { FilesTab } from './FilesTab';
import { MembersTab } from './MembersTab';

type HubTab = 'assignments' | 'files' | 'members' | 'chat';

function parseTab(raw: string | null): HubTab {
  if (raw === 'files' || raw === 'members' || raw === 'chat' || raw === 'assignments') return raw;
  return 'assignments';
}

function parseChannel(raw: string | null): ChatChannelKind {
  return raw === 'ai' ? 'ai' : 'general';
}

export function ClassHubPage() {
  const { id = '' } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const meQuery = useMe();
  const { t } = useI18n();
  const client = useQueryClient();
  const { ask, dialog } = useConfirm();

  const tab = parseTab(searchParams.get('tab'));
  const channel = parseChannel(searchParams.get('channel'));

  const [sidebarOpen, setSidebarOpen] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth > 860 : true,
  );
  const [renameOpen, setRenameOpen] = useState(false);
  const [renameValue, setRenameValue] = useState('');

  useEffect(() => {
    setRenameOpen(false);
  }, [id]);

  const detail = useQuery({
    queryKey: ['class', id],
    queryFn: () => classHubApi.getClass(id),
    enabled: id !== '',
  });

  const classes = useQuery({
    queryKey: ['classes'],
    queryFn: classHubApi.listClasses,
  });

  const teachers = useQuery({
    queryKey: ['class-teachers', id],
    queryFn: () => classHubApi.listTeachers(id),
    enabled: id !== '',
  });

  const chatChannels = useQuery({
    queryKey: ['chat-channels'],
    queryFn: classChatApi.listChannels,
    retry: false,
    refetchInterval: 30_000,
  });

  const refreshChannels = () => {
    client.invalidateQueries({ queryKey: ['chat-channels'] });
  };

  const refreshClass = () => {
    client.invalidateQueries({ queryKey: ['class', id] });
    client.invalidateQueries({ queryKey: ['classes'] });
  };

  const renameMut = useMutation({
    mutationFn: (name: string) => classHubApi.renameClass(id, name),
    onSuccess: () => {
      refreshClass();
      setRenameOpen(false);
    },
  });

  const archiveMut = useMutation({
    mutationFn: () => classHubApi.archiveClass(id),
    onSuccess: refreshClass,
  });

  const selectTab = (nextTab: HubTab, nextChannel?: ChatChannelKind) => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', nextTab);
    if (nextTab === 'chat') {
      next.set('channel', nextChannel ?? 'general');
    } else {
      next.delete('channel');
    }
    setSearchParams(next, { replace: true });
    if (typeof window !== 'undefined' && window.innerWidth <= 860) {
      setSidebarOpen(false);
    }
  };

  if (detail.isPending || !meQuery.data) {
    return (
      <div className="ch-scroll">
        <Loading />
      </div>
    );
  }

  if (detail.isError) {
    return (
      <div className="ch-scroll">
        <Link className="back-link" to="/classes" viewTransition>
          <Icon name="back" />
          <span>{t.classes.all}</span>
        </Link>
        <ErrorAlert error={detail.error} />
      </div>
    );
  }

  const cls = detail.data;
  const me = meQuery.data;
  const isActive = cls.status === 'active';
  const isTeacher = me.role === 'teacher';
  const canArchive = isActive && (cls.myRole === 'owner' || me.role === 'admin');
  const otherClasses = (classes.data ?? []).filter((c) => c.id !== cls.id);
  const unreadMap = unreadByClass(chatChannels.data ?? []);
  const currentUnread = unreadMap[cls.id] ?? 0;

  const sectionTitle = () => {
    switch (tab) {
      case 'assignments':
        return t.classes.tabAssignments;
      case 'files':
        return t.classes.tabFiles;
      case 'members':
        return t.classes.tabMembers;
      case 'chat':
        return channel === 'ai' ? t.classes.channelAi : `# ${t.classes.channelGeneral}`;
    }
  };

  const onRenameSubmit = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = renameValue.trim();
    if (!trimmed) return;
    renameMut.mutate(trimmed);
  };

  return (
    <div className={`ch-workspace${sidebarOpen ? '' : ' is-collapsed'}`}>
      <div
        className="ch-backdrop"
        aria-hidden="true"
        onClick={() => setSidebarOpen(false)}
      />

      {/* Collapsible Left Class Sidebar */}
      <aside className="ch-sidebar" aria-label={cls.name}>
        <div className="ch-sb-back-row">
          <Link className="ch-sb-back" to="/classes" viewTransition>
            <Icon name="back" size={16} />
            <span>{t.classes.all}</span>
          </Link>
        </div>

        <div className="ch-sb-class">
          <span
            className="ch-sb-tile"
            style={{ background: isActive ? classTileColor(cls.id) : '#5a5a60' }}
            aria-hidden="true"
          >
            {classMonogram(cls.name)}
          </span>
          <div className="ch-sb-name">{cls.name}</div>
        </div>

        <nav className="ch-sb-nav" aria-label={cls.name}>
          <button
            type="button"
            className={`ch-sb-item${tab === 'assignments' ? ' active' : ''}`}
            onClick={() => selectTab('assignments')}
          >
            <span className="ch-sb-item-left">
              <span className="ch-sb-ic"><Icon name="exam" size={15} /></span>
              <span className="ch-sb-item-label">{t.classes.tabAssignments}</span>
            </span>
          </button>

          <button
            type="button"
            className={`ch-sb-item${tab === 'files' ? ' active' : ''}`}
            onClick={() => selectTab('files')}
          >
            <span className="ch-sb-item-left">
              <span className="ch-sb-ic"><Icon name="book" size={15} /></span>
              <span className="ch-sb-item-label">{t.classes.tabFiles}</span>
            </span>
          </button>

          <button
            type="button"
            className={`ch-sb-item${tab === 'members' ? ' active' : ''}`}
            onClick={() => selectTab('members')}
          >
            <span className="ch-sb-item-left">
              <span className="ch-sb-ic"><Icon name="users" size={15} /></span>
              <span className="ch-sb-item-label">{t.classes.tabMembers}</span>
            </span>
          </button>

          <div className="ch-sb-divider">{t.classes.channelsSection}</div>

          <button
            type="button"
            className={`ch-sb-item${tab === 'chat' && channel === 'general' ? ' active' : ''}`}
            onClick={() => selectTab('chat', 'general')}
          >
            <span className="ch-sb-item-left">
              <span className="ch-sb-ic" aria-hidden="true">#</span>
              <span className="ch-sb-item-label">{t.classes.channelGeneral}</span>
            </span>
            {currentUnread > 0 && (
              <span
                className="ch-sb-count"
                aria-label={t.classes.chat.unreadLabel(currentUnread)}
              >
                {currentUnread > 99 ? '99+' : currentUnread}
              </span>
            )}
          </button>

          <button
            type="button"
            className={`ch-sb-item${tab === 'chat' && channel === 'ai' ? ' active' : ''}`}
            onClick={() => selectTab('chat', 'ai')}
          >
            <span className="ch-sb-item-left">
              <span className="ch-sb-ic"><Icon name="chat" size={15} /></span>
              <span className="ch-sb-item-label">{t.classes.channelAi}</span>
            </span>
          </button>

          {otherClasses.length > 0 && (
            <>
              <div className="ch-sb-divider">{t.classes.switchClass}</div>
              {otherClasses.map((other) => (
                <Link
                  key={other.id}
                  className="ch-sb-item"
                  to={`/classes/${other.id}`}
                  viewTransition
                  onClick={() => {
                    if (typeof window !== 'undefined' && window.innerWidth <= 860) {
                      setSidebarOpen(false);
                    }
                  }}
                >
                  <span className="ch-sb-item-left">
                    <span className="ch-sb-ic" aria-hidden="true">
                      {classMonogram(other.name)}
                    </span>
                    <span className="ch-sb-item-label">{other.name}</span>
                  </span>
                  {(unreadMap[other.id] ?? 0) > 0 && (
                    <span
                      className="ch-sb-count"
                      aria-label={t.classes.chat.unreadLabel(unreadMap[other.id]!)}
                    >
                      {unreadMap[other.id]! > 99 ? '99+' : unreadMap[other.id]}
                    </span>
                  )}
                </Link>
              ))}
            </>
          )}
        </nav>
      </aside>

      {/* Main Class Hub Content */}
      <section className="ch-hub">
        <header className="ch-hub-head">
          <div className="ch-hub-head-left">
            <button
              type="button"
              className="ch-toggle-btn"
              aria-label={t.classes.toggleSidebar}
              aria-expanded={sidebarOpen}
              onClick={() => setSidebarOpen((v) => !v)}
            >
              ☰
            </button>
            <h1 className="ch-hub-title">{sectionTitle()}</h1>
            {!isActive && <span className="ch-pill archived">{t.common.archived}</span>}
          </div>

          <div className="ch-hub-head-right">
            {isTeacher && isActive && (
              <button
                type="button"
                className="ch-btn sec sm"
                onClick={() => {
                  setRenameValue(cls.name);
                  setRenameOpen((v) => !v);
                }}
              >
                <Icon name="pencil" size={14} />
                <span>{t.classes.rename}</span>
              </button>
            )}
            {canArchive && (
              <button
                type="button"
                className="ch-btn danger sm"
                disabled={archiveMut.isPending}
                onClick={() =>
                  ask({
                    title: t.classes.archiveAsk,
                    body: t.classes.archiveBody,
                    action: t.classes.archive,
                    run: () => archiveMut.mutate(),
                  })
                }
              >
                <Icon name="archive" size={14} />
                <span>{t.classes.archive}</span>
              </button>
            )}
          </div>
        </header>

        {renameOpen && isTeacher && isActive && (
          <form className="ch-rename-bar" onSubmit={onRenameSubmit}>
            <input
              type="text"
              value={renameValue}
              onChange={(e) => setRenameValue(e.target.value)}
              maxLength={120}
              required
              autoFocus
              aria-label={t.classes.name}
            />
            <button type="submit" className="ch-btn red sm" disabled={renameMut.isPending}>
              {t.common.save}
            </button>
            <button
              type="button"
              className="ch-btn sec sm"
              onClick={() => setRenameOpen(false)}
            >
              {t.common.cancel}
            </button>
          </form>
        )}

        {(renameMut.isError || archiveMut.isError) && (
          <div style={{ padding: '10px 20px 0' }}>
            <ErrorAlert error={renameMut.error ?? archiveMut.error} />
          </div>
        )}

        <div className="ch-hub-body">
          {tab === 'assignments' && <AssignmentsTab cls={cls} role={me.role} />}
          {tab === 'files' && (
            <FilesTab
              cls={cls}
              me={me}
              teachers={teachers.data ?? []}
              onGoAssignments={() => selectTab('assignments')}
            />
          )}
          {tab === 'members' && (
            <MembersTab
              cls={cls}
              me={me}
              teachers={teachers.data ?? []}
              teachersLoading={teachers.isPending}
              teachersError={teachers.error}
            />
          )}
          {tab === 'chat' && (
            <ChatTab
              cls={cls}
              me={me}
              teachers={teachers.data ?? []}
              channelKind={channel}
              channels={chatChannels.data ?? []}
              channelsLoading={chatChannels.isPending}
              channelsError={chatChannels.error}
              onChannelsChange={refreshChannels}
              onGoAssignments={() => selectTab('assignments')}
            />
          )}
        </div>
      </section>

      {dialog}
    </div>
  );
}
