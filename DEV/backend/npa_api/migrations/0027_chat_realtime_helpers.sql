-- Realtime Group Chat helpers & chat-attachment RLS on class_files (#384).
-- Additive only: enforces max 5 attachments/message, adds hardened SECURITY DEFINER helpers
-- for atomic per-channel seq increment, chat quota locking, member display names, and
-- scoped RLS policies allowing active class members to store/delete `source = 'chat'` files
-- in the class's read-only `File từ Chat` folder.

alter table message_attachments
  add constraint message_attachments_position_max_chk check (position <= 4);

-- Atomically increments channels.last_seq for an active class member allowed to post.
-- Enforces mute (`muted_for_students`) unless caller is a class teacher or holds `chat.announce`.
create function app.next_channel_seq(p_channel_id uuid) returns bigint
language sql security definer set search_path = public, pg_temp as $$
  update channels ch
  set last_seq = ch.last_seq + 1
  where ch.id = p_channel_id
    and app.user_id() is not null
    and app.is_channel_member(p_channel_id)
    and app.is_active_class(ch.class_id)
    and (
      ch.muted_for_students = false
      or app.is_class_teacher(ch.class_id)
      or app.has_class_permission(ch.class_id, 'chat.announce')
    )
  returning ch.last_seq
$$;

-- True iff p_folder_id is the auto-provisioned `File từ Chat` system folder of p_class_id
-- and caller is a teacher or active student of p_class_id.
create function app.is_chat_files_folder(p_folder_id uuid, p_class_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select app.user_id() is not null
    and p_folder_id is not null
    and (app.is_class_teacher(p_class_id) or app.is_class_student(p_class_id))
    and exists (
      select 1 from class_folders f
      where f.id = p_folder_id
        and f.class_id = p_class_id
        and f.is_system = true
        and f.system_key = 'chat_files'
    )
$$;

-- Locks the class row FOR UPDATE for any active class member uploading a chat attachment.
-- Returns storage_quota_bytes, or NULL if caller is not an active member of an active class.
create function app.lock_class_for_chat_quota(p_class_id uuid) returns bigint
language sql security definer set search_path = public, pg_temp as $$
  select c.storage_quota_bytes
  from classes c
  where c.id = p_class_id
    and app.user_id() is not null
    and c.status = 'active'
    and (app.is_class_teacher(p_class_id) or app.is_class_student(p_class_id))
  for update
$$;

-- True iff caller may delete a `source = 'chat'` class_files row (uploader, teacher, or chat.moderate).
create function app.can_delete_chat_file(p_file_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select app.user_id() is not null
    and exists (
      select 1 from class_files cf
      where cf.id = p_file_id
        and cf.source = 'chat'
        and app.is_active_class(cf.class_id)
        and (app.is_class_teacher(cf.class_id) or app.is_class_student(cf.class_id))
        and (
          cf.uploader_id = app.user_id()
          or app.is_class_teacher(cf.class_id)
          or app.has_class_permission(cf.class_id, 'chat.moderate')
        )
    )
$$;

-- Returns display_name and role for members of p_class_id (no email/phone).
-- Returns 0 rows unless caller is a teacher or active student of p_class_id.
create function app.class_member_names(p_class_id uuid)
returns table (user_id uuid, display_name text, role text)
language sql stable security definer set search_path = public, pg_temp as $$
  select u.id as user_id, u.display_name, u.role
  from users u
  where app.user_id() is not null
    and (app.is_class_teacher(p_class_id) or app.is_class_student(p_class_id))
    and (
      exists (
        select 1 from class_teachers ct
        where ct.class_id = p_class_id and ct.teacher_id = u.id
      )
      or exists (
        select 1 from class_members cm
        where cm.class_id = p_class_id and cm.student_id = u.id and cm.removed_at is null
      )
    )
$$;

revoke execute on function
  app.next_channel_seq(uuid),
  app.is_chat_files_folder(uuid, uuid),
  app.lock_class_for_chat_quota(uuid),
  app.can_delete_chat_file(uuid),
  app.class_member_names(uuid)
  from public;

grant execute on function
  app.next_channel_seq(uuid),
  app.is_chat_files_folder(uuid, uuid),
  app.lock_class_for_chat_quota(uuid),
  app.can_delete_chat_file(uuid),
  app.class_member_names(uuid)
  to npa_teacher, npa_student;

-- Allow active class members to insert `source = 'chat'` files into `File từ Chat`
-- and delete them when removing a chat message (uploader, teacher, or chat.moderate).
create policy class_files_chat_insert on class_files for insert
  to npa_teacher, npa_student
  with check (
    app.user_id() is not null
    and (app.is_class_teacher(class_id) or app.is_class_student(class_id))
    and app.is_active_class(class_id)
    and source = 'chat'
    and uploader_id = app.user_id()
    and app.is_chat_files_folder(folder_id, class_id)
  );

create policy class_files_chat_delete on class_files for delete
  to npa_teacher, npa_student
  using (app.can_delete_chat_file(id));
