-- RDG-07: the one main cause a teacher gives a wrong question of a finished attempt.
-- Apart from attempt_comments, so either can exist alone. Like them it survives a regrade.
create table attempt_error_causes (
  attempt_id uuid not null,
  teacher_id uuid not null,
  question_number int not null check (question_number > 0),
  cause text not null check (cause in ('vocabulary', 'paraphrase', 'trap', 'grammar', 'time', 'spelling')),
  updated_at timestamptz not null,
  primary key (attempt_id, question_number),
  foreign key (attempt_id, teacher_id) references attempts (id, teacher_id)
);

-- Students get no grant: they read causes only through the API, after release.
grant select, insert, update, delete on attempt_error_causes to npa_teacher;
alter table attempt_error_causes enable row level security;
create policy attempt_error_causes_teacher on attempt_error_causes for all to npa_teacher
  using (teacher_id = app.user_id()) with check (teacher_id = app.user_id());

-- Same as 0015, plus the cause while the latest run marks the question wrong.
-- Either part of a row may be null: a cause without a comment, or a comment without a cause.
create or replace function app.attempt_feedback(p_attempt uuid)
returns jsonb language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce(jsonb_agg(jsonb_build_object('number', number, 'comment', c.body, 'updatedAt', c.updated_at,
                                               'cause', e.cause) order by number), '[]')
  from (select question_number as number, body, updated_at from attempt_comments
        where attempt_id = p_attempt) c
  full join (select x.question_number as number, x.cause
             from attempt_error_causes x
             join keys.grading_items i on i.question_number = x.question_number and not i.correct
             where x.attempt_id = p_attempt
               and i.run_id = (select r.id from keys.grading_runs r where r.attempt_id = p_attempt
                               order by r.run desc limit 1)) e using (number)
$$;
