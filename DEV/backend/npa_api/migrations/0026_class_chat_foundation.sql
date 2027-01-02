-- Class Chat foundation: channels, channel_reads, messages, message_attachments,
-- message_reactions, auto-provisioned default `Chung` channel, and deny-by-default RLS (#383).
-- Additive only: existing tables keep all columns; existing classes get default `Chung` channel.

create table channels (
  id uuid primary key default gen_random_uuid(),
  class_id uuid not null references classes (id) on delete cascade,
  slug text not null,
  name text not null,
  is_default boolean not null default false,
  muted_for_students boolean not null default false,
  last_seq bigint not null default 0 check (last_seq >= 0),
  created_at timestamptz not null default now(),
  unique (class_id, slug)
);

create index channels_class_id_idx on channels (class_id, created_at);

-- Backfill default `Chung` channel for all existing classes.
insert into channels (class_id, slug, name, is_default)
select id, 'general', 'Chung', true
from classes
on conflict (class_id, slug) do nothing;

-- Auto-provision default `Chung` channel whenever a new class is created.
create function app.classes_add_default_channel() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  insert into channels (class_id, slug, name, is_default)
  values (new.id, 'general', 'Chung', true)
  on conflict (class_id, slug) do nothing;
  return new;
end $$;

create trigger classes_add_default_channel after insert on classes
  for each row execute function app.classes_add_default_channel();
revoke execute on function app.classes_add_default_channel() from public;

create table channel_reads (
  channel_id uuid not null references channels (id) on delete cascade,
  user_id uuid not null references users (id) on delete cascade,
  last_read_seq bigint not null default 0 check (last_read_seq >= 0),
  updated_at timestamptz not null default now(),
  primary key (channel_id, user_id)
);

create table messages (
  id uuid primary key,
  channel_id uuid not null references channels (id) on delete cascade,
  sender_id uuid null references users (id) on delete set null,
  sender_kind text not null default 'user' check (sender_kind in ('user', 'ai')),
  client_msg_id uuid null,
  seq bigint not null check (seq > 0),
  body text not null default '',
  reply_to_id uuid null references messages (id) on delete set null,
  is_pinned boolean not null default false,
  edited_at timestamptz null,
  deleted_at timestamptz null,
  search_tsv tsvector generated always as (to_tsvector('simple', coalesce(body, ''))) stored,
  created_at timestamptz not null default now(),
  unique (channel_id, seq)
);

create unique index messages_client_msg_id_idx
  on messages (channel_id, sender_id, client_msg_id) where client_msg_id is not null;
create index messages_channel_seq_desc_idx
  on messages (channel_id, seq desc);
create index messages_search_tsv_idx
  on messages using gin (search_tsv);

create table message_attachments (
  message_id uuid not null references messages (id) on delete cascade,
  file_id uuid not null references class_files (id) on delete cascade,
  position smallint not null default 0 check (position >= 0),
  created_at timestamptz not null default now(),
  primary key (message_id, file_id)
);

create index message_attachments_file_idx on message_attachments (file_id);

create table message_reactions (
  message_id uuid not null references messages (id) on delete cascade,
  user_id uuid not null references users (id) on delete cascade,
  emoji text not null check (emoji in ('👍', '❤️', '😂', '🙏', '🔥')),
  created_at timestamptz not null default now(),
  primary key (message_id, user_id, emoji)
);

-- SECURITY DEFINER helpers for chat RLS and class presence queries.
-- Every helper enforces app.user_id() is not null and class membership to prevent cross-tenant oracle leaks.
create function app.channel_class_id(p_channel_id uuid) returns uuid
language sql stable security definer set search_path = public, pg_temp as $$
  select c.class_id
  from channels c
  where c.id = p_channel_id
    and app.user_id() is not null
    and (app.is_class_teacher(c.class_id) or app.is_class_student(c.class_id))
$$;

create function app.is_channel_member(p_channel_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select app.user_id() is not null
    and exists (
      select 1 from channels ch
      where ch.id = p_channel_id
        and (app.is_class_teacher(ch.class_id) or app.is_class_student(ch.class_id))
    )
$$;

create function app.is_message_channel_member(p_message_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select app.user_id() is not null
    and exists (
      select 1 from messages m
      where m.id = p_message_id
        and app.is_channel_member(m.channel_id)
    )
$$;

create function app.message_class_id(p_message_id uuid) returns uuid
language sql stable security definer set search_path = public, pg_temp as $$
  select ch.class_id
  from messages m
  join channels ch on ch.id = m.channel_id
  where m.id = p_message_id
    and app.user_id() is not null
    and (app.is_class_teacher(ch.class_id) or app.is_class_student(ch.class_id))
$$;

-- True iff caller may attach/detach p_file_id on p_message_id:
-- same class_id for message and file, active class, and caller is message sender or class teacher/moderator.
create function app.can_edit_message_attachments(p_message_id uuid, p_file_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select app.user_id() is not null
    and exists (
      select 1
      from messages m
      join channels ch on ch.id = m.channel_id
      join class_files cf on cf.id = p_file_id
      where m.id = p_message_id
        and cf.class_id = ch.class_id
        and app.is_active_class(ch.class_id)
        and (app.is_class_teacher(ch.class_id) or app.is_class_student(ch.class_id))
        and (
          m.sender_id = app.user_id()
          or app.is_class_teacher(ch.class_id)
          or app.has_class_permission(ch.class_id, 'chat.moderate')
        )
    )
$$;

-- Lists user IDs of teachers and active students in p_class_id for presence queries.
-- Returns 0 rows unless caller is a teacher or active student of p_class_id.
create function app.class_member_user_ids(p_class_id uuid) returns table (user_id uuid)
language sql stable security definer set search_path = public, pg_temp as $$
  select ct.teacher_id as user_id
  from class_teachers ct
  where ct.class_id = p_class_id
    and app.user_id() is not null
    and (app.is_class_teacher(p_class_id) or app.is_class_student(p_class_id))
  union
  select cm.student_id as user_id
  from class_members cm
  where cm.class_id = p_class_id
    and cm.removed_at is null
    and app.user_id() is not null
    and (app.is_class_teacher(p_class_id) or app.is_class_student(p_class_id))
$$;

revoke execute on function
  app.channel_class_id(uuid),
  app.is_channel_member(uuid),
  app.is_message_channel_member(uuid),
  app.message_class_id(uuid),
  app.can_edit_message_attachments(uuid, uuid),
  app.class_member_user_ids(uuid)
  from public;

grant execute on function
  app.channel_class_id(uuid),
  app.is_channel_member(uuid),
  app.is_message_channel_member(uuid),
  app.message_class_id(uuid),
  app.can_edit_message_attachments(uuid, uuid),
  app.class_member_user_ids(uuid)
  to npa_teacher, npa_student;

-- Grants (npa_app has no direct table privileges; access goes through SET LOCAL ROLE).
grant select, update on channels to npa_teacher;
grant select on channels to npa_student;
grant select, insert, update on channel_reads to npa_teacher, npa_student;
grant select, insert, update on messages to npa_teacher, npa_student;
grant select, insert, delete on message_attachments to npa_teacher, npa_student;
grant select, insert, delete on message_reactions to npa_teacher, npa_student;
grant select on channels, channel_reads, messages, message_attachments, message_reactions to npa_admin;

-- Enable & force RLS on every new table (deny-by-default when app.user_id() is unset).
alter table channels enable row level security;
alter table channels force row level security;
alter table channel_reads enable row level security;
alter table channel_reads force row level security;
alter table messages enable row level security;
alter table messages force row level security;
alter table message_attachments enable row level security;
alter table message_attachments force row level security;
alter table message_reactions enable row level security;
alter table message_reactions force row level security;

-- channels policies
create policy channels_teacher_select on channels for select
  to npa_teacher using (app.is_class_teacher(class_id));
create policy channels_student_select on channels for select
  to npa_student using (app.is_class_student(class_id));
create policy channels_admin_select on channels for select
  to npa_admin using (app.user_id() is not null);
create policy channels_teacher_update on channels for update
  to npa_teacher
  using (app.is_class_teacher(class_id) and app.is_active_class(class_id))
  with check (app.is_class_teacher(class_id) and app.is_active_class(class_id));

-- channel_reads policies
create policy channel_reads_member_select on channel_reads for select
  to npa_teacher, npa_student
  using (user_id = app.user_id() and app.is_channel_member(channel_id));
create policy channel_reads_member_insert on channel_reads for insert
  to npa_teacher, npa_student
  with check (user_id = app.user_id() and app.is_channel_member(channel_id));
create policy channel_reads_member_update on channel_reads for update
  to npa_teacher, npa_student
  using (user_id = app.user_id() and app.is_channel_member(channel_id))
  with check (user_id = app.user_id() and app.is_channel_member(channel_id));
create policy channel_reads_admin_select on channel_reads for select
  to npa_admin using (app.user_id() is not null);

-- messages policies
create policy messages_member_select on messages for select
  to npa_teacher, npa_student
  using (app.is_channel_member(channel_id));
create policy messages_member_insert on messages for insert
  to npa_teacher, npa_student
  with check (
    app.is_channel_member(channel_id)
    and app.is_active_class(app.channel_class_id(channel_id))
    and (
      (sender_kind = 'user' and sender_id = app.user_id())
      or (sender_kind = 'ai' and sender_id is null)
    )
  );
create policy messages_member_update on messages for update
  to npa_teacher, npa_student
  using (
    app.is_channel_member(channel_id)
    and app.is_active_class(app.channel_class_id(channel_id))
    and (
      sender_id = app.user_id()
      or app.is_class_teacher(app.channel_class_id(channel_id))
      or app.has_class_permission(app.channel_class_id(channel_id), 'chat.moderate')
    )
  )
  with check (
    app.is_channel_member(channel_id)
    and app.is_active_class(app.channel_class_id(channel_id))
    and (
      sender_id = app.user_id()
      or app.is_class_teacher(app.channel_class_id(channel_id))
      or app.has_class_permission(app.channel_class_id(channel_id), 'chat.moderate')
    )
  );
create policy messages_admin_select on messages for select
  to npa_admin using (app.user_id() is not null);

-- message_attachments policies
create policy message_attachments_member_select on message_attachments for select
  to npa_teacher, npa_student
  using (app.is_message_channel_member(message_id));
create policy message_attachments_member_insert on message_attachments for insert
  to npa_teacher, npa_student
  with check (app.can_edit_message_attachments(message_id, file_id));
create policy message_attachments_member_delete on message_attachments for delete
  to npa_teacher, npa_student
  using (app.can_edit_message_attachments(message_id, file_id));
create policy message_attachments_admin_select on message_attachments for select
  to npa_admin using (app.user_id() is not null);

-- message_reactions policies
create policy message_reactions_member_select on message_reactions for select
  to npa_teacher, npa_student
  using (app.is_message_channel_member(message_id));
create policy message_reactions_member_insert on message_reactions for insert
  to npa_teacher, npa_student
  with check (
    user_id = app.user_id()
    and app.is_message_channel_member(message_id)
    and app.is_active_class(app.message_class_id(message_id))
  );
create policy message_reactions_member_delete on message_reactions for delete
  to npa_teacher, npa_student
  using (
    user_id = app.user_id()
    and app.is_message_channel_member(message_id)
    and app.is_active_class(app.message_class_id(message_id))
  );
create policy message_reactions_admin_select on message_reactions for select
  to npa_admin using (app.user_id() is not null);
