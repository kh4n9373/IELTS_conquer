-- An invite code stops working while its teacher is locked, and works again after the unlock.
-- Same functions as in 0002 plus that one condition; `create or replace` keeps the owner and the grants.
-- Entering a class holds the teacher's row, so a lock lands either before it (the code is refused)
-- or after it (the student is in).

create or replace function app.invite_preview(p_code text, p_now timestamptz)
returns table (class_name text)
language sql stable security definer set search_path = public, pg_temp as $$
  select c.name from invites i join classes c on c.id = i.class_id join users u on u.id = i.teacher_id
  where i.code = upper(trim(p_code))
    and i.disabled_at is null and i.expires_at > p_now and c.status = 'active' and u.status <> 'locked'
$$;

create or replace function app.register_student(
  p_code text, p_email text, p_password_hash text, p_name text,
  p_ai_consent boolean, p_terms_version text, p_now timestamptz
) returns uuid language plpgsql security definer set search_path = public, pg_temp as $$
declare v_invite invites%rowtype; v_id uuid;
begin
  select i.* into v_invite from invites i join classes c on c.id = i.class_id join users u on u.id = i.teacher_id
  where i.code = upper(trim(p_code))
    and i.disabled_at is null and i.expires_at > p_now and c.status = 'active' and u.status <> 'locked'
  for share of u;
  if not found then raise exception 'invite_invalid'; end if;

  begin
    insert into users (email, password_hash, display_name, role, teacher_id, age_confirmed_at)
    values (lower(trim(p_email)), p_password_hash, p_name, 'student', v_invite.teacher_id, p_now)
    returning id into v_id;
  exception when unique_violation then
    raise exception 'email_taken';
  end;

  insert into class_members (class_id, teacher_id, student_id)
  values (v_invite.class_id, v_invite.teacher_id, v_id);
  insert into consents (user_id, purpose, terms_version, granted) values
    (v_id, 'core_learning', p_terms_version, true),
    (v_id, 'ai_processing', p_terms_version, p_ai_consent);
  return v_id;
end $$;

create or replace function app.join_class(p_code text, p_now timestamptz)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare v_invite invites%rowtype; v_student users%rowtype;
begin
  select * into v_student from users where id = app.user_id() and role = 'student' and status = 'active';
  if not found then raise exception 'invite_invalid'; end if;

  select i.* into v_invite from invites i join classes c on c.id = i.class_id join users u on u.id = i.teacher_id
  where i.code = upper(trim(p_code))
    and i.disabled_at is null and i.expires_at > p_now and c.status = 'active' and u.status <> 'locked'
  for share of u;
  if not found then raise exception 'invite_invalid'; end if;
  if v_invite.teacher_id <> v_student.teacher_id then raise exception 'other_teacher'; end if;

  insert into class_members (class_id, teacher_id, student_id)
  values (v_invite.class_id, v_invite.teacher_id, v_student.id)
  on conflict (class_id, student_id) do update set removed_at = null, joined_at = p_now
    where class_members.removed_at is not null;
end $$;
