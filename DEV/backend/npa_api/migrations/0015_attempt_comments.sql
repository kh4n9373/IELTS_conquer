-- RDG-06: a teacher's comment on one question of a finished attempt.
-- Keyed by attempt and question, not by grading run, so it survives a regrade (S6).
create table attempt_comments (
  attempt_id uuid not null,
  teacher_id uuid not null,
  question_number int not null check (question_number > 0),
  body text not null check (length(body) between 1 and 2000),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null,
  primary key (attempt_id, question_number),
  foreign key (attempt_id, teacher_id) references attempts (id, teacher_id)
);

-- Students get no grant: they read comments only through the API, after release.
grant select, insert, update, delete on attempt_comments to npa_teacher;
alter table attempt_comments enable row level security;
create policy attempt_comments_teacher on attempt_comments for all to npa_teacher
  using (teacher_id = app.user_id()) with check (teacher_id = app.user_id());

-- The caller checks ownership and release first, as for app.attempt_review_row.
create function app.attempt_feedback(p_attempt uuid)
returns jsonb language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce(jsonb_agg(jsonb_build_object('number', c.question_number, 'comment', c.body,
                                               'updatedAt', c.updated_at) order by c.question_number), '[]')
  from attempt_comments c where c.attempt_id = p_attempt
$$;
revoke execute on function app.attempt_feedback(uuid) from public;
grant execute on function app.attempt_feedback(uuid) to npa_app;
