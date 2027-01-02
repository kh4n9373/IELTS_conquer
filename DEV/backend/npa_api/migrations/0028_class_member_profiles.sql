-- Class member public profiles helper (display_name, role, avatar_url) for Class Chat (#412).
-- Additive only: keeps app.class_member_names untouched for backwards compatibility,
-- exposes only users.avatar_url (HTTPS URL constrained in 0010), never email or phone.

create function app.class_member_profiles(p_class_id uuid)
returns table (user_id uuid, display_name text, role text, avatar_url text)
language sql stable security definer set search_path = public, pg_temp as $$
  select u.id as user_id, u.display_name, u.role, u.avatar_url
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

revoke execute on function app.class_member_profiles(uuid) from public;
grant execute on function app.class_member_profiles(uuid) to npa_teacher, npa_student;
