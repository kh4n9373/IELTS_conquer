-- The reading text of a finished attempt, for the student who took it: the review chat hands it to the AI.
-- Per section the typed body, else the text read from its passage pages, as for the explanations.
-- The student read this text in the exam room. No answer, key or teacher data is in it.
create function app.attempt_passages(p_attempt uuid)
returns jsonb language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce(jsonb_agg(jsonb_build_object(
      'numbers', (select coalesce(jsonb_agg(q.number order by q.number), '[]')
                  from questions q where q.section_id = s.id),
      'text', coalesce(nullif(s.body, ''), (
        select string_agg(p.text, E'\n' order by p.page) from page_texts p
        join test_assets f on f.id = p.asset_id and f.kind = 'student_pdf'
        where f.test_id = s.test_id and p.page = any(s.passage_pages)), '')) order by s.position), '[]')
  from attempts a
  join assignments g on g.id = a.assignment_id
  join sections s on s.test_id = g.test_id
  where a.id = p_attempt and a.student_id = app.user_id() and a.status <> 'in_progress'
$$;
revoke execute on function app.attempt_passages(uuid) from public;
grant execute on function app.attempt_passages(uuid) to npa_student;
