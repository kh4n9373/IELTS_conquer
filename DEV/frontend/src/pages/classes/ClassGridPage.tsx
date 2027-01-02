import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { useMe } from '../../app/session';
import { Empty, ErrorAlert, Icon, Loading } from '../../components/ui';
import { classChatApi } from '../../lib/class-chat-api';
import { unreadByClass } from '../../lib/class-chat-utils';
import { classHubApi } from '../../lib/class-hub-api';
import { classMonogram, classTileColor } from '../../lib/class-hub-utils';
import { useI18n } from '../../lib/i18n';

type Filter = 'active' | 'archived' | 'all';

export function ClassGridPage() {
  const me = useMe();
  const { t, formatDate } = useI18n();
  const client = useQueryClient();
  const isTeacher = me.data?.role === 'teacher';

  const [filter, setFilter] = useState<Filter>('active');
  const [creatingOpen, setCreatingOpen] = useState(false);
  const [name, setName] = useState('');

  const classes = useQuery({
    queryKey: ['classes'],
    queryFn: classHubApi.listClasses,
  });

  const chatChannels = useQuery({
    queryKey: ['chat-channels'],
    queryFn: classChatApi.listChannels,
    retry: false,
    refetchInterval: 30_000,
  });

  const unreadMap = unreadByClass(chatChannels.data ?? []);

  const create = useMutation({
    mutationFn: (className: string) => classHubApi.createClass(className),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ['classes'] });
      setName('');
      setCreatingOpen(false);
    },
  });

  const allClasses = classes.data ?? [];
  const activeCount = allClasses.filter((c) => c.status === 'active').length;
  const archivedCount = allClasses.length - activeCount;
  const visible = allClasses.filter((c) => (filter === 'all' ? true : c.status === filter));

  const onCreate = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) return;
    create.mutate(trimmed);
  };

  return (
    <div className="stack">
      <div className="ch-grid-head">
        <div>
          <p className="ch-grid-kicker">{t.classes.eyebrow}</p>
          <h1 className="ch-grid-title">{t.classes.all}</h1>
          {allClasses.length > 0 && (
            <p className="muted">{t.classes.summary(activeCount, archivedCount)}</p>
          )}
        </div>
        <div className="ch-grid-actions">
          <div className="ch-filter-pills" role="group" aria-label={t.classes.list}>
            <button
              type="button"
              className={`ch-filter-pill${filter === 'active' ? ' active' : ''}`}
              onClick={() => setFilter('active')}
            >
              {t.classes.filterActive} ({activeCount})
            </button>
            <button
              type="button"
              className={`ch-filter-pill${filter === 'archived' ? ' active' : ''}`}
              onClick={() => setFilter('archived')}
            >
              {t.classes.filterArchived} ({archivedCount})
            </button>
            <button
              type="button"
              className={`ch-filter-pill${filter === 'all' ? ' active' : ''}`}
              onClick={() => setFilter('all')}
            >
              {t.classes.filterAll} ({allClasses.length})
            </button>
          </div>
          {isTeacher && (
            <button
              type="button"
              className="ch-btn red"
              onClick={() => setCreatingOpen((v) => !v)}
            >
              <Icon name="plus" size={16} />
              <span>{t.classes.newClass}</span>
            </button>
          )}
        </div>
      </div>

      {isTeacher && creatingOpen && (
        <form className="ch-create-bar" onSubmit={onCreate}>
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={t.classes.name}
            maxLength={120}
            required
            autoFocus
            aria-label={t.classes.name}
          />
          <button type="submit" className="ch-btn red" disabled={create.isPending}>
            {create.isPending ? t.classes.creating : t.classes.create}
          </button>
          <button
            type="button"
            className="ch-btn sec"
            onClick={() => {
              setCreatingOpen(false);
              create.reset();
            }}
          >
            {t.common.cancel}
          </button>
        </form>
      )}

      <ErrorAlert error={classes.error ?? create.error} />
      {classes.isPending && <Loading />}

      {!classes.isPending && visible.length === 0 && (
        <Empty title={t.classes.emptyTitle}>
          {isTeacher ? t.classes.emptyBody : t.student.noClassBody}
        </Empty>
      )}

      {visible.length > 0 && (
        <ul className="ch-class-grid">
          {visible.map((c) => {
            const archived = c.status === 'archived';
            return (
              <li key={c.id} className={`ch-class-card${archived ? ' is-archived' : ''}`}>
                <Link
                  className="ch-class-card-main"
                  to={`/classes/${c.id}`}
                  viewTransition
                >
                  <div className="ch-class-card-top">
                    <span
                      className="ch-class-tile"
                      style={{ background: archived ? '#5a5a60' : classTileColor(c.id) }}
                      aria-hidden="true"
                    >
                      {classMonogram(c.name)}
                    </span>
                    <div className="ch-class-badges">
                      {archived && <span className="ch-tag-archived">{t.common.archived}</span>}
                      {(unreadMap[c.id] ?? 0) > 0 && (
                        <span
                          className="ch-unread-slot"
                          aria-label={t.classes.chat.unreadLabel(unreadMap[c.id]!)}
                        >
                          {unreadMap[c.id]! > 99 ? '99+' : unreadMap[c.id]}
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="ch-class-name">{c.name}</div>
                  <div className="ch-class-meta">{t.classes.createdOn(formatDate(c.createdAt))}</div>
                </Link>
                <div className="ch-class-foot">
                  <Link className="ch-quick-link" to={`/classes/${c.id}?tab=chat`} viewTransition>
                    <Icon name="chat" size={14} />
                    <span>{t.classes.quickChat}</span>
                  </Link>
                  <Link className="ch-quick-link" to={`/classes/${c.id}?tab=assignments`} viewTransition>
                    <Icon name="exam" size={14} />
                    <span>{t.classes.quickAssignments}</span>
                  </Link>
                  <Link className="ch-quick-link" to={`/classes/${c.id}?tab=files`} viewTransition>
                    <Icon name="book" size={14} />
                    <span>{t.classes.quickFiles}</span>
                  </Link>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
