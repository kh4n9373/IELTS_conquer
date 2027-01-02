-- Class Files library: 3-level folder tree, read-only `File từ Chat` system folder,
-- per-class storage quota (default 2 GB), and deny-by-default RLS (#382).
-- Additive only: existing tables keep all columns; existing classes get default 2 GB quota
-- and auto-provisioned `File từ Chat` folder.

alter table classes
  add column storage_quota_bytes bigint not null default 2147483648
  check (storage_quota_bytes > 0);

create table class_folders (
  id uuid primary key default gen_random_uuid(),
  class_id uuid not null references classes (id) on delete cascade,
  parent_id uuid null,
  name text not null,
  depth smallint not null check (depth between 1 and 3),
  is_system boolean not null default false,
  system_key text null,
  created_by uuid not null references users (id),
  created_at timestamptz not null default now(),
  unique (class_id, id),
  foreign key (class_id, parent_id) references class_folders (class_id, id) on delete cascade,
  check (
    (parent_id is null and depth = 1)
    or (parent_id is not null and depth between 2 and 3)
  ),
  check (
    (is_system = false and system_key is null)
    or (is_system = true and system_key is not null and depth = 1 and parent_id is null)
  )
);

create unique index class_folders_system_key_idx
  on class_folders (class_id, system_key) where system_key is not null;
create index class_folders_class_parent_idx
  on class_folders (class_id, parent_id, created_at);

-- Backfill read-only `File từ Chat` system folder for all existing classes.
insert into class_folders (class_id, parent_id, name, depth, is_system, system_key, created_by)
select id, null, 'File từ Chat', 1, true, 'chat_files', teacher_id
from classes
on conflict (class_id, system_key) where system_key is not null do nothing;

-- Auto-provision `File từ Chat` whenever a new class is created.
create function app.classes_add_chat_folder() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  insert into class_folders (class_id, parent_id, name, depth, is_system, system_key, created_by)
  values (new.id, null, 'File từ Chat', 1, true, 'chat_files', new.teacher_id)
  on conflict (class_id, system_key) where system_key is not null do nothing;
  return new;
end $$;

create trigger classes_add_chat_folder after insert on classes
  for each row execute function app.classes_add_chat_folder();
revoke execute on function app.classes_add_chat_folder() from public;

create table class_files (
  id uuid primary key default gen_random_uuid(),
  class_id uuid not null references classes (id) on delete cascade,
  folder_id uuid null,
  uploader_id uuid not null references users (id),
  filename text not null,
  mime_type text not null,
  size_bytes bigint not null check (size_bytes > 0),
  storage_key text not null unique,
  source text not null default 'library' check (source in ('library', 'chat')),
  created_at timestamptz not null default now(),
  foreign key (class_id, folder_id) references class_folders (class_id, id) on delete cascade
);

create index class_files_class_folder_created_idx
  on class_files (class_id, folder_id, created_at desc);

-- SECURITY DEFINER helpers for RLS and serialized quota enforcement.
create function app.is_active_class(p_class_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select app.user_id() is not null
    and exists (
      select 1 from classes c where c.id = p_class_id and c.status = 'active'
    )
$$;

create function app.is_library_folder(p_folder_id uuid, p_class_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select app.user_id() is not null
    and (
      p_folder_id is null
      or exists (
        select 1 from class_folders f
        where f.id = p_folder_id and f.class_id = p_class_id and f.is_system = false
      )
    )
$$;

-- Locks the class row FOR UPDATE for teachers and students with files.manage without granting
-- UPDATE on classes to npa_student. Returns storage_quota_bytes, or NULL if caller lacks access.
create function app.lock_class_for_quota(p_class_id uuid) returns bigint
language sql security definer set search_path = public, pg_temp as $$
  select c.storage_quota_bytes
  from classes c
  where c.id = p_class_id
    and app.user_id() is not null
    and app.has_class_permission(p_class_id, 'files.manage')
    and c.status = 'active'
  for update
$$;

revoke execute on function
  app.is_active_class(uuid),
  app.is_library_folder(uuid, uuid),
  app.lock_class_for_quota(uuid)
  from public;

grant execute on function
  app.is_active_class(uuid),
  app.is_library_folder(uuid, uuid),
  app.lock_class_for_quota(uuid)
  to npa_teacher, npa_student;

-- Grants & deny-by-default RLS on class_folders and class_files.
grant select, insert, update, delete on class_folders to npa_teacher, npa_student;
grant select, insert, delete on class_files to npa_teacher, npa_student;
grant select on class_folders, class_files to npa_admin;

alter table class_folders enable row level security;
alter table class_files enable row level security;

create policy class_folders_teacher_select on class_folders for select
  to npa_teacher using (app.is_class_teacher(class_id));
create policy class_folders_student_select on class_folders for select
  to npa_student using (app.is_class_student(class_id));
create policy class_folders_admin_select on class_folders for select
  to npa_admin using (app.user_id() is not null);

create policy class_folders_manage_insert on class_folders for insert
  to npa_teacher, npa_student
  with check (
    app.has_class_permission(class_id, 'files.manage')
    and app.is_active_class(class_id)
    and is_system = false
    and system_key is null
    and created_by = app.user_id()
    and app.is_library_folder(parent_id, class_id)
  );

create policy class_folders_manage_update on class_folders for update
  to npa_teacher, npa_student
  using (
    app.has_class_permission(class_id, 'files.manage')
    and app.is_active_class(class_id)
    and is_system = false
  )
  with check (
    app.has_class_permission(class_id, 'files.manage')
    and app.is_active_class(class_id)
    and is_system = false
    and system_key is null
    and app.is_library_folder(parent_id, class_id)
  );

create policy class_folders_manage_delete on class_folders for delete
  to npa_teacher, npa_student
  using (
    app.has_class_permission(class_id, 'files.manage')
    and app.is_active_class(class_id)
    and is_system = false
  );

create policy class_files_teacher_select on class_files for select
  to npa_teacher using (app.is_class_teacher(class_id));
create policy class_files_student_select on class_files for select
  to npa_student using (app.is_class_student(class_id));
create policy class_files_admin_select on class_files for select
  to npa_admin using (app.user_id() is not null);

create policy class_files_manage_insert on class_files for insert
  to npa_teacher, npa_student
  with check (
    app.has_class_permission(class_id, 'files.manage')
    and app.is_active_class(class_id)
    and source = 'library'
    and uploader_id = app.user_id()
    and app.is_library_folder(folder_id, class_id)
  );

create policy class_files_manage_delete on class_files for delete
  to npa_teacher, npa_student
  using (
    app.has_class_permission(class_id, 'files.manage')
    and app.is_active_class(class_id)
    and source = 'library'
  );
