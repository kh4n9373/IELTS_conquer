-- Multi-teacher classes (owner + co_teacher) and cross-module RLS updates (#380).
-- Additive only: existing columns stay intact, existing classes backfill into class_teachers as owner.

create table class_teachers (
  class_id uuid not null references classes (id) on delete cascade,
  teacher_id uuid not null references users (id) on delete cascade,
  role text not null check (role in ('owner', 'co_teacher')),
  created_at timestamptz not null default now(),
  primary key (class_id, teacher_id)
);
create unique index class_teachers_one_owner_idx on class_teachers (class_id) where role = 'owner';
create index class_teachers_teacher_idx on class_teachers (teacher_id, class_id);

-- Backfill existing classes so every current teacher becomes the class owner.
insert into class_teachers (class_id, teacher_id, role)
select id, teacher_id, 'owner' from classes
on conflict (class_id, teacher_id) do nothing;

-- Keep class_teachers in sync whenever a new class is inserted.
create function app.classes_add_owner() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  insert into class_teachers (class_id, teacher_id, role)
  values (new.id, new.teacher_id, 'owner')
  on conflict (class_id, teacher_id) do nothing;
  return new;
end $$;
create trigger classes_add_owner after insert on classes
  for each row execute function app.classes_add_owner();
revoke execute on function app.classes_add_owner() from public;

-- SECURITY DEFINER membership helpers to avoid recursive RLS across tables.
create function app.is_class_teacher(p_class_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1 from class_teachers ct
    where ct.class_id = p_class_id and ct.teacher_id = app.user_id()
  )
$$;

create function app.is_class_owner(p_class_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1 from class_teachers ct
    where ct.class_id = p_class_id and ct.teacher_id = app.user_id() and ct.role = 'owner'
  )
$$;

create function app.class_owner_id(p_class_id uuid) returns uuid
language sql stable security definer set search_path = public, pg_temp as $$
  select ct.teacher_id from class_teachers ct
  where ct.class_id = p_class_id and ct.role = 'owner'
$$;

create function app.is_class_owner_student(p_class_id uuid, p_student_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1
    from class_teachers ct
    join users u on u.id = p_student_id
    where ct.class_id = p_class_id
      and ct.role = 'owner'
      and u.role = 'student'
      and u.teacher_id = ct.teacher_id
  )
$$;

create function app.is_class_student(p_class_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1 from class_members cm
    where cm.class_id = p_class_id and cm.student_id = app.user_id() and cm.removed_at is null
  )
$$;

create function app.is_my_class_student(p_student_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1
    from class_members cm
    join class_teachers ct on ct.class_id = cm.class_id
    where cm.student_id = p_student_id and ct.teacher_id = app.user_id()
  )
$$;

create function app.shares_class_with_teacher(p_teacher_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1
    from class_teachers ct1
    join class_teachers ct2 on ct2.class_id = ct1.class_id
    where ct1.teacher_id = app.user_id() and ct2.teacher_id = p_teacher_id
  )
$$;

create function app.is_student_of_teacher_class(p_teacher_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1
    from class_members cm
    join class_teachers ct on ct.class_id = cm.class_id
    where cm.student_id = app.user_id()
      and cm.removed_at is null
      and ct.teacher_id = p_teacher_id
  )
$$;

create function app.is_assignment_class_teacher(p_assignment_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1
    from assignments g
    join class_teachers ct on ct.class_id = g.class_id
    where g.id = p_assignment_id and ct.teacher_id = app.user_id()
  )
$$;

create function app.is_attempt_class_teacher(p_attempt_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1
    from attempts a
    join assignments g on g.id = a.assignment_id
    join class_teachers ct on ct.class_id = g.class_id
    where a.id = p_attempt_id and ct.teacher_id = app.user_id()
  )
$$;

create function app.is_grading_run_class_teacher(p_run_id uuid) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1
    from keys.grading_runs r
    join attempts a on a.id = r.attempt_id
    join assignments g on g.id = a.assignment_id
    join class_teachers ct on ct.class_id = g.class_id
    where r.id = p_run_id and ct.teacher_id = app.user_id()
  )
$$;

-- Controlled lookup for adding a co-teacher by email: requires active caller who is admin or class owner.
create function app.lookup_teacher_by_email(p_class_id uuid, p_email text)
returns table (id uuid, email text, display_name text, role text, status text)
language sql stable security definer set search_path = public, pg_temp as $$
  select u.id, u.email, u.display_name, u.role, u.status
  from users u
  where app.user_id() is not null
    and (
      app.is_class_owner(p_class_id)
      or exists (
        select 1 from users caller
        where caller.id = app.user_id() and caller.role = 'admin' and caller.status = 'active'
      )
    )
    and lower(u.email) = lower(trim(p_email))
$$;

-- Controlled read-only projections of test metadata for class-scoped assignments/review/stats
-- so co_teachers never gain direct access to another teacher's authoring tables.
create function app.assignment_test_title(p_assignment_id uuid) returns text
language sql stable security definer set search_path = public, pg_temp as $$
  select t.title
  from assignments g
  join tests t on t.id = g.test_id
  where g.id = p_assignment_id
    and app.is_class_teacher(g.class_id)
$$;

create function app.attempt_question_info(p_attempt_id uuid, p_number int)
returns table (status text, known boolean)
language sql stable security definer set search_path = public, pg_temp as $$
  select a.status,
         exists (
           select 1 from assignments g join questions q on q.test_id = g.test_id
           where g.id = a.assignment_id and q.number = p_number
         ) as known
  from attempts a
  join assignments g on g.id = a.assignment_id
  where a.id = p_attempt_id
    and app.is_class_teacher(g.class_id)
$$;

create function app.assignment_stats_meta(p_assignment_id uuid) returns jsonb
language sql stable security definer set search_path = public, pg_temp as $$
  select jsonb_build_object(
    'durationMinutes', t.duration_minutes,
    'questions', coalesce((
      select jsonb_agg(jsonb_build_object(
        'number', q.number,
        'questionType', q.question_type,
        'prompt', q.prompt,
        'options', q.options,
        'title', s.title,
        'explanation', e.correct,
        'source', e.source
      ) order by q.number)
      from questions q
      join sections s on s.id = q.section_id
      left join keys.answer_key_items k on k.question_number = q.number
        and k.version_id = (
          select v.id from keys.answer_key_versions v
          where v.test_id = q.test_id and v.approved_at is not null
          order by v.version desc limit 1
        )
      left join keys.question_explanations e on e.question_id = q.id
        and e.accepted @> k.answers and e.accepted <@ k.answers
      where q.test_id = g.test_id
    ), '[]'::jsonb)
  )
  from assignments g
  join tests t on t.id = g.test_id
  where g.id = p_assignment_id
    and app.is_class_teacher(g.class_id)
$$;

revoke execute on function
  app.is_class_teacher(uuid),
  app.is_class_owner(uuid),
  app.class_owner_id(uuid),
  app.is_class_owner_student(uuid, uuid),
  app.is_class_student(uuid),
  app.is_my_class_student(uuid),
  app.shares_class_with_teacher(uuid),
  app.is_student_of_teacher_class(uuid),
  app.is_assignment_class_teacher(uuid),
  app.is_attempt_class_teacher(uuid),
  app.is_grading_run_class_teacher(uuid),
  app.lookup_teacher_by_email(uuid, text),
  app.assignment_test_title(uuid),
  app.attempt_question_info(uuid, int),
  app.assignment_stats_meta(uuid)
  from public;

grant execute on function
  app.is_class_teacher(uuid),
  app.is_class_owner(uuid),
  app.class_owner_id(uuid),
  app.is_class_owner_student(uuid, uuid),
  app.is_class_student(uuid),
  app.is_my_class_student(uuid),
  app.shares_class_with_teacher(uuid),
  app.is_student_of_teacher_class(uuid),
  app.is_assignment_class_teacher(uuid),
  app.is_attempt_class_teacher(uuid),
  app.is_grading_run_class_teacher(uuid)
  to npa_teacher, npa_student, npa_admin;

grant execute on function app.lookup_teacher_by_email(uuid, text) to npa_teacher, npa_admin;
grant execute on function
  app.assignment_test_title(uuid),
  app.attempt_question_info(uuid, int),
  app.assignment_stats_meta(uuid)
  to npa_teacher;

-- Drop single-teacher composite FKs on class-scoped tables; keep assignments (test_id, teacher_id) intact.
alter table class_members drop constraint class_members_class_id_teacher_id_fkey;
alter table class_members add constraint class_members_class_id_fkey
  foreign key (class_id) references classes (id);

alter table invites drop constraint invites_class_id_teacher_id_fkey;
alter table invites add constraint invites_class_id_fkey
  foreign key (class_id) references classes (id);

alter table assignments drop constraint assignments_class_id_teacher_id_fkey;
alter table assignments add constraint assignments_class_id_fkey
  foreign key (class_id) references classes (id);

alter table attempt_comments drop constraint attempt_comments_attempt_id_teacher_id_fkey;
alter table attempt_comments add constraint attempt_comments_attempt_id_fkey
  foreign key (attempt_id) references attempts (id);

alter table attempt_error_causes drop constraint attempt_error_causes_attempt_id_teacher_id_fkey;
alter table attempt_error_causes add constraint attempt_error_causes_attempt_id_fkey
  foreign key (attempt_id) references attempts (id);

-- Grants & RLS for class_teachers (deny-by-default when app.user_id is unset).
grant select, insert, delete on class_teachers to npa_teacher, npa_admin;
grant select on class_teachers to npa_student;
grant select, update on classes to npa_admin;

alter table class_teachers enable row level security;

create policy class_teachers_teacher_read on class_teachers for select
  to npa_teacher using (app.is_class_teacher(class_id));
create policy class_teachers_owner_insert on class_teachers for insert
  to npa_teacher with check (app.is_class_owner(class_id) and role = 'co_teacher');
create policy class_teachers_owner_delete on class_teachers for delete
  to npa_teacher using (app.is_class_owner(class_id) and role = 'co_teacher');
create policy class_teachers_student_read on class_teachers for select
  to npa_student using (app.is_class_student(class_id));
create policy class_teachers_admin on class_teachers for all
  to npa_admin using (app.user_id() is not null) with check (app.user_id() is not null);

-- Update classroom RLS policies to use class_teachers.
drop policy classes_teacher on classes;
create policy classes_teacher_select on classes for select
  to npa_teacher using (teacher_id = app.user_id() or app.is_class_teacher(id));
create policy classes_teacher_insert on classes for insert
  to npa_teacher with check (teacher_id = app.user_id());
create policy classes_teacher_update on classes for update
  to npa_teacher
  using (app.is_class_teacher(id) and (status <> 'archived' or app.is_class_owner(id)))
  with check (
    app.is_class_teacher(id)
    and teacher_id = app.class_owner_id(id)
    and (status <> 'archived' or app.is_class_owner(id))
  );
create policy classes_admin_select on classes for select
  to npa_admin using (app.user_id() is not null);
create policy classes_admin_update on classes for update
  to npa_admin using (app.user_id() is not null) with check (app.user_id() is not null);

drop policy members_teacher on class_members;
create policy members_teacher on class_members for all
  to npa_teacher
  using (app.is_class_teacher(class_id))
  with check (
    app.is_class_teacher(class_id)
    and teacher_id = app.class_owner_id(class_id)
    and app.is_class_owner_student(class_id, student_id)
  );

drop policy invites_teacher on invites;
create policy invites_teacher on invites for all
  to npa_teacher
  using (app.is_class_teacher(class_id))
  with check (
    app.is_class_teacher(class_id)
    and teacher_id = app.class_owner_id(class_id)
  );

-- Update identity RLS so co-teachers can read students and fellow teachers in shared classes.
drop policy users_teacher_students on users;
create policy users_teacher_students on users for select
  to npa_teacher using (teacher_id = app.user_id() or app.is_my_class_student(id));
create policy users_class_co_teachers on users for select
  to npa_teacher using (role = 'teacher' and app.shares_class_with_teacher(id));
create policy users_student_class_teachers on users for select
  to npa_student using (role = 'teacher' and app.is_student_of_teacher_class(id));

-- Update delivery & review RLS policies to use class_teachers (authoring tables remain strictly owner-only).
drop policy assignments_teacher on assignments;
create policy assignments_teacher_select on assignments for select
  to npa_teacher using (app.is_class_teacher(class_id));
create policy assignments_teacher_insert on assignments for insert
  to npa_teacher with check (teacher_id = app.user_id() and app.is_class_teacher(class_id));
create policy assignments_teacher_update on assignments for update
  to npa_teacher using (app.is_class_teacher(class_id))
  with check (app.is_class_teacher(class_id));

drop policy recipients_teacher on assignment_recipients;
create policy recipients_teacher on assignment_recipients for all
  to npa_teacher using (app.is_assignment_class_teacher(assignment_id))
  with check (app.is_assignment_class_teacher(assignment_id));

drop policy attempts_teacher on attempts;
create policy attempts_teacher on attempts for select
  to npa_teacher using (app.is_assignment_class_teacher(assignment_id));

drop policy answers_teacher on attempt_answers;
create policy answers_teacher on attempt_answers for select
  to npa_teacher using (app.is_attempt_class_teacher(attempt_id));

drop policy late_answers_teacher on late_answers;
create policy late_answers_teacher on late_answers for select
  to npa_teacher using (app.is_attempt_class_teacher(attempt_id));

drop policy grading_runs_teacher on keys.grading_runs;
create policy grading_runs_teacher on keys.grading_runs for select
  to npa_teacher using (app.is_attempt_class_teacher(attempt_id));

drop policy grading_items_teacher on keys.grading_items;
create policy grading_items_teacher on keys.grading_items for select
  to npa_teacher using (app.is_grading_run_class_teacher(run_id));

drop policy attempt_comments_teacher on attempt_comments;
create policy attempt_comments_teacher on attempt_comments for all
  to npa_teacher using (app.is_attempt_class_teacher(attempt_id))
  with check (app.is_attempt_class_teacher(attempt_id) and teacher_id = app.user_id());

drop policy attempt_error_causes_teacher on attempt_error_causes;
create policy attempt_error_causes_teacher on attempt_error_causes for all
  to npa_teacher using (app.is_attempt_class_teacher(attempt_id))
  with check (app.is_attempt_class_teacher(attempt_id) and teacher_id = app.user_id());

-- Extend app.attempt_result_row with classTeacherIds so ResultQueries._own authorizes co-teachers
-- and revokes access immediately upon removal from class_teachers.
create or replace function app.attempt_result_row(p_attempt uuid, p_cutoff timestamptz)
returns jsonb language sql stable security definer set search_path = public, pg_temp as $$
  select jsonb_build_object(
    'attemptId', a.id, 'studentId', a.student_id, 'teacherId', a.teacher_id, 'status', a.status,
    'classTeacherIds', coalesce((select jsonb_agg(ct.teacher_id) from class_teachers ct
                                 where ct.class_id = g.class_id), '[]'::jsonb),
    'number', a.number, 'mode', a.mode, 'finalizedAt', a.finalized_at,
    'testTitle', (select t.title from tests t where t.id = g.test_id),
    'assignment', jsonb_build_object('id', g.id, 'releasePolicy', g.release_policy, 'releaseAt', g.release_at,
                                     'dueAt', g.due_at, 'maxAttempts', g.max_attempts),
    'isTrial', (g.is_trial or exists (select 1 from classes c where c.id = g.class_id and c.is_trial)
                or exists (select 1 from users u where u.id = a.student_id and u.is_trial)),
    'sections', coalesce((select jsonb_agg(jsonb_build_object('position', s.position, 'title', s.title,
              'unitsPrimary', to_jsonb(s.units_primary), 'unitsSecondary', to_jsonb(s.units_secondary),
              'numbers', (select coalesce(jsonb_agg(q.number order by q.number), '[]'::jsonb)
                          from questions q where q.section_id = s.id)) order by s.position)
            from sections s where s.test_id = g.test_id), '[]'),
    'facts', jsonb_build_object(
      'ownFinal', (select count(*) from attempts x where x.assignment_id = g.id
                   and x.student_id = a.student_id and x.status <> 'in_progress'),
      'openAttempts', (select count(*) from attempts x where x.assignment_id = g.id and x.status = 'in_progress'
                       and x.deadline_at >= p_cutoff),
      'activeRecipients', (select count(*) from assignment_recipients r where r.assignment_id = g.id
                           and (exists (select 1 from attempts x where x.assignment_id = g.id
                                        and x.student_id = r.student_id)
                                or exists (select 1 from class_members m where m.class_id = g.class_id
                                           and m.student_id = r.student_id and m.removed_at is null))),
      'recipientsDone', (select count(*) from assignment_recipients r where r.assignment_id = g.id
                         and (select count(*) from attempts x where x.assignment_id = g.id
                              and x.student_id = r.student_id and x.status <> 'in_progress') >= g.max_attempts)),
    'run', (select jsonb_build_object('run', r.run, 'keyVersionId', r.key_version_id,
              'rulesVersion', r.rules_version, 'testType', r.test_type, 'correct', r.correct, 'total', r.total,
              'percent', r.percent, 'band', r.band, 'bandTableVersion', r.band_table_version,
              'scoreUpdatedAt', (select max(x.created_at) from keys.grading_runs x
                                 where x.attempt_id = a.id and x.score_changed_after_release))
            from keys.grading_runs r where r.attempt_id = a.id order by r.run desc limit 1),
    'items', coalesce((select jsonb_agg(jsonb_build_object('number', i.question_number, 'given', i.given,
              'correct', i.correct, 'reason', i.reason, 'accepted', i.accepted) order by i.question_number)
            from keys.grading_items i
            where i.run_id = (select r.id from keys.grading_runs r where r.attempt_id = a.id
                              order by r.run desc limit 1)), '[]')
  )
  from attempts a join assignments g on g.id = a.assignment_id where a.id = p_attempt
$$;
