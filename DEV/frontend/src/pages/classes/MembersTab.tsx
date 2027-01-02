import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Avatar, Empty, ErrorAlert, Icon, Loading, useConfirm } from '../../components/ui';
import type { ClassDetail, ClassTeacher, Invite, Me, StudentPermission } from '../../lib/api';
import { classHubApi, STUDENT_PERMISSIONS } from '../../lib/class-hub-api';
import { resolveInvitesPanelState } from '../../lib/class-hub-utils';
import { useI18n } from '../../lib/i18n';

function InviteTicket({
  invite,
  canDisable,
  busy,
  onDisable,
}: {
  invite: Invite;
  canDisable: boolean;
  busy: boolean;
  onDisable: () => void;
}) {
  const { t, formatDate } = useI18n();
  const [copy, setCopy] = useState<'idle' | 'done' | 'failed'>('idle');
  const timer = useRef<number | undefined>(undefined);
  const link = `${window.location.origin}/join/${invite.code}`;

  useEffect(() => () => window.clearTimeout(timer.current), []);

  const copyLink = async () => {
    window.clearTimeout(timer.current);
    try {
      await navigator.clipboard.writeText(link);
      setCopy('done');
    } catch {
      setCopy('failed');
    }
    timer.current = window.setTimeout(() => setCopy('idle'), 2400);
  };

  return (
    <li className="ticket">
      <div className="ticket-main">
        <span className="code">{invite.code}</span>
        <span className="muted">{t.classes.expires(formatDate(invite.expiresAt))}</span>
      </div>
      <div className="ticket-actions">
        <button
          type="button"
          className={`secondary copy-btn${copy === 'done' ? ' is-done' : ''}`}
          onClick={copyLink}
        >
          <Icon name={copy === 'done' ? 'check' : 'copy'} />
          <span aria-live="polite">
            {copy === 'done'
              ? t.classes.copied
              : copy === 'failed'
                ? t.classes.copyFailed
                : t.classes.copyLink}
          </span>
        </button>
        {canDisable && (
          <button
            type="button"
            className="danger"
            onClick={onDisable}
            disabled={busy}
            aria-label={t.classes.disableLabel(invite.code)}
          >
            {t.classes.disable}
          </button>
        )}
      </div>
    </li>
  );
}

export function MembersTab({
  cls,
  me,
  teachers,
  teachersLoading,
  teachersError,
}: {
  cls: ClassDetail;
  me: Me;
  teachers: ClassTeacher[];
  teachersLoading: boolean;
  teachersError: unknown;
}) {
  const { t } = useI18n();
  const client = useQueryClient();
  const { ask, dialog } = useConfirm();
  const [teacherEmail, setTeacherEmail] = useState('');

  const isTeacher = me.role === 'teacher';
  const isOwnerOrAdmin = me.role === 'admin' || cls.myRole === 'owner';
  const isActive = cls.status === 'active';
  const myPerms = cls.myPermissions ?? [];
  const canSeeInvites = isTeacher || myPerms.includes('members.invite');

  // Students with members.invite fetch invites from GET /api/classes/:id/invites
  const invitesQuery = useQuery({
    queryKey: ['class-invites', cls.id],
    queryFn: () => classHubApi.listInvites(cls.id),
    enabled: canSeeInvites && !isTeacher,
  });

  const {
    invites,
    loading: invitesLoading,
    showEmpty: showNoInvites,
  } = resolveInvitesPanelState({
    isTeacher,
    clsInvites: cls.invites,
    queryInvites: invitesQuery.data,
    queryPending: invitesQuery.isPending,
  });

  const refreshAll = () => {
    client.invalidateQueries({ queryKey: ['class', cls.id] });
    client.invalidateQueries({ queryKey: ['class-teachers', cls.id] });
    client.invalidateQueries({ queryKey: ['class-invites', cls.id] });
  };

  const addTeacherMut = useMutation({
    mutationFn: (email: string) => classHubApi.addTeacher(cls.id, email),
    onSuccess: () => {
      setTeacherEmail('');
      refreshAll();
    },
  });

  const removeTeacherMut = useMutation({
    mutationFn: (teacherId: string) => classHubApi.removeTeacher(cls.id, teacherId),
    onSuccess: refreshAll,
  });

  const removeStudentMut = useMutation({
    mutationFn: (studentId: string) => classHubApi.removeStudent(cls.id, studentId),
    onSuccess: refreshAll,
  });

  const updatePermsMut = useMutation({
    mutationFn: ({
      studentId,
      permissions,
    }: {
      studentId: string;
      permissions: StudentPermission[];
    }) => classHubApi.updateMemberPermissions(cls.id, studentId, permissions),
    onSuccess: refreshAll,
  });

  const createInviteMut = useMutation({
    mutationFn: () => classHubApi.createInvite(cls.id, 14),
    onSuccess: refreshAll,
  });

  const disableInviteMut = useMutation({
    mutationFn: (inviteId: string) => classHubApi.disableInvite(inviteId),
    onSuccess: refreshAll,
  });

  const onAddTeacher = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = teacherEmail.trim();
    if (!trimmed) return;
    addTeacherMut.mutate(trimmed);
  };

  const togglePermission = (
    studentId: string,
    current: StudentPermission[],
    perm: StudentPermission,
  ) => {
    const next = current.includes(perm)
      ? current.filter((p) => p !== perm)
      : [...current, perm];
    updatePermsMut.mutate({ studentId, permissions: next });
  };

  const anyError =
    teachersError ??
    invitesQuery.error ??
    addTeacherMut.error ??
    removeTeacherMut.error ??
    removeStudentMut.error ??
    updatePermsMut.error ??
    createInviteMut.error ??
    disableInviteMut.error;

  const members = cls.members ?? [];

  return (
    <div className="ch-scroll">
      <ErrorAlert error={anyError} />

      {/* 1. Teachers Panel */}
      <section className="ch-panel" aria-label={t.classes.teachersSection}>
        <div className="ch-panel-head">
          <h3>{t.classes.teachersSection}</h3>
          <span>{t.classes.teachersCount(teachers.length)}</span>
        </div>

        {isOwnerOrAdmin && isActive && (
          <form className="ch-add-form" onSubmit={onAddTeacher}>
            <input
              type="email"
              value={teacherEmail}
              onChange={(e) => setTeacherEmail(e.target.value)}
              placeholder={t.classes.addTeacherPlaceholder}
              aria-label={t.classes.addTeacherPlaceholder}
              required
            />
            <button type="submit" className="ch-btn red" disabled={addTeacherMut.isPending}>
              {addTeacherMut.isPending ? t.classes.addingTeacher : t.classes.addTeacherBtn}
            </button>
          </form>
        )}

        {teachersLoading && (
          <div style={{ padding: '14px 16px' }}>
            <Loading />
          </div>
        )}

        {!teachersLoading &&
          teachers.map((teacher) => (
            <div key={teacher.id} className="ch-person-row">
              <div className="ch-person-id">
                <Avatar name={teacher.displayName} size={34} />
                <div>
                  <div className="ch-person-name">
                    <span>{teacher.displayName}</span>
                    <span className={`ch-role-badge ${teacher.role === 'owner' ? 'owner' : 'co'}`}>
                      {teacher.role === 'owner' ? t.classes.roleOwner : t.classes.roleCoTeacher}
                    </span>
                  </div>
                  <div className="ch-person-email">{teacher.email}</div>
                </div>
              </div>

              {isOwnerOrAdmin && teacher.role === 'co_teacher' && (
                <button
                  type="button"
                  className="ch-btn danger sm"
                  disabled={removeTeacherMut.isPending}
                  onClick={() =>
                    ask({
                      title: t.classes.removeTeacherAsk(teacher.displayName),
                      body: t.classes.removeTeacherBody,
                      action: t.classes.removeTeacher,
                      run: () => removeTeacherMut.mutate(teacher.id),
                    })
                  }
                >
                  {t.classes.removeTeacher}
                </button>
              )}
            </div>
          ))}
      </section>

      {/* 2. Invites Panel (visible to teachers AND students with members.invite) */}
      {canSeeInvites && (
        <section className="ch-panel" aria-label={t.classes.invites}>
          <div className="ch-panel-head">
            <h3>{t.classes.invites}</h3>
            <span>{invites.length}</span>
          </div>
          <div className="ch-invites-body">
            {invitesLoading && <Loading />}
            {showNoInvites && <p className="muted">{t.classes.noInvites}</p>}
            {invites.length > 0 && (
              <ul className="tickets">
                {invites.map((invite) => (
                  <InviteTicket
                    key={invite.id}
                    invite={invite}
                    canDisable={isTeacher}
                    busy={disableInviteMut.isPending}
                    onDisable={() => disableInviteMut.mutate(invite.id)}
                  />
                ))}
              </ul>
            )}
            {isActive && (
              <div>
                <button
                  type="button"
                  className="ch-btn red"
                  disabled={createInviteMut.isPending}
                  onClick={() => createInviteMut.mutate()}
                >
                  <Icon name="plus" size={15} />
                  <span>{t.classes.newInvite}</span>
                </button>
              </div>
            )}
          </div>
        </section>
      )}

      {/* 3. Students & 4 Delegated Permissions Panel */}
      {isTeacher ? (
        <section className="ch-panel" aria-label={t.classes.students(members.length)}>
          <div className="ch-panel-head">
            <h3>{t.classes.students(members.length)}</h3>
            <span>{t.classes.studentPermsHint}</span>
          </div>
          {members.length === 0 ? (
            <div style={{ padding: '16px' }}>
              <Empty title={t.classes.noStudentsTitle}>{t.classes.noStudentsBody}</Empty>
            </div>
          ) : (
            members.map((m) => {
              const perms = m.permissions ?? [];
              return (
                <div key={m.id} className="ch-person-row">
                  <div className="ch-person-id">
                    <Avatar name={m.displayName} size={34} />
                    <div>
                      <div className="ch-person-name">{m.displayName}</div>
                      <div className="ch-person-email">{m.email}</div>
                    </div>
                  </div>

                  <div className="ch-perm-grid">
                    {STUDENT_PERMISSIONS.map((perm) => {
                      const on = perms.includes(perm);
                      return (
                        <button
                          key={perm}
                          type="button"
                          role="switch"
                          aria-checked={on}
                          className={`ch-sw${on ? ' on' : ''}`}
                          disabled={!isActive || updatePermsMut.isPending}
                          onClick={() => togglePermission(m.id, perms, perm)}
                        >
                          <span className="ch-sw-track" aria-hidden="true">
                            <span className="ch-sw-thumb" />
                          </span>
                          <span>{t.classes.perms[perm]}</span>
                        </button>
                      );
                    })}

                    <button
                      type="button"
                      className="ch-btn danger sm"
                      disabled={removeStudentMut.isPending}
                      aria-label={t.classes.removeLabel(m.displayName)}
                      onClick={() =>
                        ask({
                          title: t.classes.removeAsk(m.displayName),
                          body: t.classes.removeBody,
                          action: t.classes.remove,
                          run: () => removeStudentMut.mutate(m.id),
                        })
                      }
                    >
                      {t.classes.remove}
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </section>
      ) : (
        <section className="ch-panel" aria-label={t.classes.yourPermsTitle}>
          <div className="ch-panel-head">
            <h3>{t.classes.yourPermsTitle}</h3>
          </div>
          <div className="ch-invites-body">
            {myPerms.length === 0 ? (
              <p className="muted">{t.classes.yourPermsEmpty}</p>
            ) : (
              <div className="ch-perm-grid">
                {myPerms.map((perm) => (
                  <span key={perm} className="ch-sw on" style={{ cursor: 'default' }}>
                    {t.classes.perms[perm]}
                  </span>
                ))}
              </div>
            )}
          </div>
        </section>
      )}

      {dialog}
    </div>
  );
}
