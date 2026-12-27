-- Same body as 0014, plus the options: a key may be only the label of one ("iv" for "iv. Text").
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
        'accepted', coalesce(k.answers, '{}'),
        'options', to_jsonb(q.options)) order by q.number)
      from questions q
      left join keys.answer_key_items k on k.version_id = v_key and k.question_number = q.number
      where q.test_id = v_test.id), '[]'),
    'answers', coalesce((select jsonb_agg(jsonb_build_object('number', x.question_number, 'value', x.value)
        order by x.question_number) from attempt_answers x where x.attempt_id = p_attempt), '[]')
  );
end $$;
