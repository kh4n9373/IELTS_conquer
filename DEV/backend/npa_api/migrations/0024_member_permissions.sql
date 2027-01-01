-- Delegated student permissions on class_members and members.invite RLS (#381).
-- Additive only: existing rows default to '{}', deny-by-default when app.user_id is unset.

alter table class_members
  add column permissions text[] not null default '{}',
  add constraint class_members_permissions_check
    check (permissions <@ array['files.manage', 'chat.moderate', 'chat.announce', 'members.invite']::text[]);

-- Admin can read and update delegated permissions on class_members (deny-by-default without app.user_id).
grant select, update (permissions) on class_members to npa_admin;

create policy members_admin_select on class_members for select
  to npa_admin using (app.user_id() is not null);
create policy members_admin_update on class_members for update
  to npa_admin using (app.user_id() is not null) with check (app.user_id() is not null);

-- SECURITY DEFINER helper: true iff app.user_id() is a class teacher or an active student with p_perm.
create function app.has_class_permission(p_class_id uuid, p_perm text) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select app.user_id() is not null
    and p_perm is not null
    and (
      exists (
        select 1 from class_teachers ct
        where ct.class_id = p_class_id and ct.teacher_id = app.user_id()
      )
      or exists (
        select 1 from class_members cm
        where cm.class_id = p_class_id
          and cm.student_id = app.user_id()
          and cm.removed_at is null
          and p_perm = any(cm.permissions)
      )
    )
$$;

-- Active class + unlocked class owner check for student invite RLS.
create function app.class_allows_student_invite(p_class_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select app.user_id() is not null
    and exists (
      select 1
      from classes c
      join users u on u.id = c.teacher_id
      where c.id = p_class_id
        and c.status = 'active'
        and u.status <> 'locked'
    )
$$;

revoke execute on function
  app.has_class_permission(uuid, text),
  app.class_allows_student_invite(uuid)
  from public;

grant execute on function app.has_class_permission(uuid, text)
  to npa_teacher, npa_student, npa_admin;
grant execute on function app.class_allows_student_invite(uuid)
  to npa_student;

-- Students with members.invite may view and create invites for their active, unlocked-owner class.
grant select, insert on invites to npa_student;

create policy invites_student_select on invites for select
  to npa_student
  using (
    app.has_class_permission(class_id, 'members.invite')
    and app.class_allows_student_invite(class_id)
  );

create policy invites_student_insert on invites for insert
  to npa_student
  with check (
    app.has_class_permission(class_id, 'members.invite')
    and app.class_allows_student_invite(class_id)
    and teacher_id = app.class_owner_id(class_id)
  );
