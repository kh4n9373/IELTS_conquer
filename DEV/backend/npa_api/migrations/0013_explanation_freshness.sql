-- An explanation is shown only while the approved answers are the ones it was written for.
-- `accepted` holds those answers; the default '{}' never matches a real key, so such a row stays hidden.
alter table keys.question_explanations add column accepted text[] not null default '{}';

-- Keys could not change after publishing until now, so every stored text was written for the current key.
update keys.question_explanations e
set accepted = i.answers
from questions q, keys.answer_key_items i
where q.id = e.question_id and i.question_number = q.number
  and i.version_id = (select v.id from keys.answer_key_versions v
                      where v.test_id = e.test_id and v.approved_at is not null
                      order by v.version desc limit 1);

-- A stale explanation reads as missing. Compared both ways, so the order of the answers does not matter.
create or replace function app.attempt_review_row(p_attempt uuid)
returns jsonb language sql stable security definer set search_path = public, pg_temp as $$
  select jsonb_build_object(
    'testId', g.test_id,
    'jobActive', exists (select 1 from explain_jobs j where j.test_id = g.test_id
                         and j.state in ('queued', 'running')),
    'lastJobAt', (select max(j.created_at) from explain_jobs j where j.test_id = g.test_id),
    'questions', coalesce((select jsonb_agg(jsonb_build_object(
        'number', q.number, 'type', q.question_type, 'sectionTitle', s.title,
        'prompt', q.prompt, 'options', to_jsonb(q.options),
        'hasKey', coalesce(cardinality(k.answers), 0) > 0,
        'explanation', (select jsonb_build_object('correct', e.correct, 'options', e.options)
                        from keys.question_explanations e
                        where e.question_id = q.id and e.accepted @> k.answers and e.accepted <@ k.answers))
        order by q.number)
      from questions q join sections s on s.id = q.section_id
      left join keys.answer_key_items k on k.question_number = q.number
        and k.version_id = (select v.id from keys.answer_key_versions v
                            where v.test_id = g.test_id and v.approved_at is not null
                            order by v.version desc limit 1)
      where q.test_id = g.test_id), '[]')
  )
  from attempts a join assignments g on g.id = a.assignment_id where a.id = p_attempt
$$;
