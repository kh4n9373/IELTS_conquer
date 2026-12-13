-- S15: the result shows each passage with the Units it covers. Answers are tied to Units only
-- through their passage, so the result carries the passage's Units, never a per-Unit score.

-- Raw result for the API, which decides whether it may be shown (release policy).
-- An attempt past its deadline and grace period is as good as over, so it never holds a release back.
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
              'percent', r.percent, 'band', r.band, 'bandTableVersion', r.band_table_version)
            from keys.grading_runs r where r.attempt_id = a.id order by r.run desc limit 1),
    'items', coalesce((select jsonb_agg(jsonb_build_object('number', i.question_number, 'given', i.given,
              'correct', i.correct, 'reason', i.reason, 'accepted', i.accepted) order by i.question_number)
            from keys.grading_items i
            where i.run_id = (select r.id from keys.grading_runs r where r.attempt_id = a.id
                              order by r.run desc limit 1)), '[]')
  )
  from attempts a join assignments g on g.id = a.assignment_id where a.id = p_attempt
$$;
