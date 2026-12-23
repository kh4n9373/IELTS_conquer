-- S6: a teacher corrects a published answer key and every handed-in attempt is graded again.
-- Old key versions and old grading runs are never touched: each correction only adds rows.

-- True when this run changed a score the student could already see.
alter table keys.grading_runs add column score_changed_after_release boolean not null default false;

-- One more run for a finished attempt, for the test's latest approved key. Returns whether the score changed.
-- run and items have the shape of app.attempt_store_grade.
create function app.attempt_store_regrade(p_attempt uuid, p_released boolean, p_run jsonb, p_items jsonb)
returns boolean language plpgsql security definer set search_path = public, pg_temp as $$
declare v_att attempts; v_key uuid; v_prev keys.grading_runs; v_changed boolean; v_run uuid;
begin
  select * into v_att from attempts where id = p_attempt and teacher_id = app.user_id();
  if not found then raise exception 'not_found'; end if;
  if v_att.status = 'in_progress' then raise exception 'attempt_open'; end if;
  select v.id into v_key from keys.answer_key_versions v join assignments g on g.test_id = v.test_id
  where g.id = v_att.assignment_id and v.approved_at is not null order by v.version desc limit 1;
  if v_key is null or v_key is distinct from (p_run ->> 'keyVersionId')::uuid then
    raise exception 'stale_key';
  end if;
  select * into v_prev from keys.grading_runs where attempt_id = p_attempt order by run desc limit 1;
  v_changed := coalesce(v_prev.correct <> (p_run ->> 'correct')::int, false);
  insert into keys.grading_runs (attempt_id, teacher_id, run, key_version_id, rules_version, test_type,
                                 correct, total, percent, band, band_table_version, score_changed_after_release)
  values (p_attempt, v_att.teacher_id, coalesce(v_prev.run, 0) + 1, v_key, p_run ->> 'rulesVersion',
          p_run ->> 'testType', (p_run ->> 'correct')::int, (p_run ->> 'total')::int,
          (p_run ->> 'percent')::numeric, p_run ->> 'band', p_run ->> 'bandTableVersion',
          v_changed and p_released)
  returning id into v_run;
  insert into keys.grading_items (run_id, teacher_id, question_number, given, correct, reason, accepted)
  select v_run, v_att.teacher_id, (i ->> 'number')::int, i ->> 'given', (i ->> 'correct')::boolean,
         i ->> 'reason', coalesce(array(select jsonb_array_elements_text(i -> 'accepted')), '{}')
  from jsonb_array_elements(p_items) i;
  return v_changed;
end $$;
revoke execute on function app.attempt_store_regrade(uuid, boolean, jsonb, jsonb) from public;
grant execute on function app.attempt_store_regrade(uuid, boolean, jsonb, jsonb) to npa_teacher;

-- A correction holds the test row for update. Grading shares that lock before it reads the key, so a
-- submit either lands before the correction (and is graded again by it) or reads the new key.
create or replace function app.attempt_lock_for_grading(p_attempt uuid)
returns jsonb language plpgsql security definer set search_path = public, pg_temp as $$
declare v_att attempts; v_test tests; v_key uuid;
begin
  select * into v_att from attempts where id = p_attempt for update;
  if not found or v_att.status <> 'in_progress' then return null; end if;
  select t.* into v_test from tests t join assignments g on g.test_id = t.id where g.id = v_att.assignment_id
  for share of t;
  select id into v_key from keys.answer_key_versions
  where test_id = v_test.id and approved_at is not null order by version desc limit 1;
  return jsonb_build_object(
    'teacherId', v_att.teacher_id, 'studentId', v_att.student_id, 'deadlineAt', v_att.deadline_at,
    'testType', v_test.test_type, 'rules', v_test.grading_rules, 'keyVersionId', v_key,
    'questions', coalesce((select jsonb_agg(jsonb_build_object(
        'number', q.number, 'type', q.question_type, 'wordLimit', q.word_limit, 'group', q.answer_group,
        'accepted', coalesce(k.answers, '{}')) order by q.number)
      from questions q
      left join keys.answer_key_items k on k.version_id = v_key and k.question_number = q.number
      where q.test_id = v_test.id), '[]'),
    'answers', coalesce((select jsonb_agg(jsonb_build_object('number', x.question_number, 'value', x.value)
        order by x.question_number) from attempt_answers x where x.attempt_id = p_attempt), '[]')
  );
end $$;

-- Same body as 0012, plus when a released score last changed.
create or replace function app.attempt_result_row(p_attempt uuid, p_cutoff timestamptz)
returns jsonb language sql stable security definer set search_path = public, pg_temp as $$
  select jsonb_build_object(
    'attemptId', a.id, 'studentId', a.student_id, 'teacherId', a.teacher_id, 'status', a.status,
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
      -- A removed student who never started cannot finish, so they do not hold back the group.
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

-- Lock order everywhere: tests, then explain_jobs. The foreign key alone took the test lock after the
-- insert, which could deadlock with a key correction.
create or replace function app.explain_enqueue(p_test uuid)
returns void language sql security definer set search_path = public, pg_temp as $$
  select 1 from tests where id = p_test for key share;
  insert into explain_jobs (test_id, teacher_id)
  select t.id, t.teacher_id from tests t where t.id = p_test
  on conflict (test_id) where state in ('queued', 'running') do nothing
$$;
