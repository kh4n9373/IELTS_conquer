-- A worker without MinerU takes only the files that it can read. The two-argument form stays for a worker with
-- MinerU, for the version that still runs during an update and for the one that a rollback puts back.
create function app.ocr_claim(p_now timestamptz, p_lease_until timestamptz, p_scans boolean)
returns table (id uuid, asset_id uuid, teacher_id uuid, attempts int, provider_job_id text)
language plpgsql security definer set search_path = public, pg_temp as $$
#variable_conflict use_column
begin
  -- A worker that died on its last attempt leaves a lease nobody may renew.
  update ocr_jobs j
  set state = 'failed', error_code = 'lease_expired', lease_until = null, finished_at = p_now
  where j.id in (
    select c.id from ocr_jobs c
    where c.state = 'running' and c.lease_until < p_now and c.attempts >= 3
    for update skip locked
  );

  return query
  update ocr_jobs j
  set state = 'running', attempts = j.attempts + 1, lease_until = p_lease_until
  where j.id = (
    select c.id from ocr_jobs c
    join test_assets a on a.id = c.asset_id
    join tests t on t.id = a.test_id
    where c.attempts < 3
      and a.ocr_approved_at is not null
      and (p_scans or (a.kind = 'student_pdf' and a.has_text_layer))
      and t.status <> 'archived'
      and ((c.state = 'queued' and (c.lease_until is null or c.lease_until <= p_now))
        or (c.state = 'running' and c.lease_until < p_now))
    order by c.created_at
    limit 1
    for update of c skip locked
  )
  returning j.id, j.asset_id, j.teacher_id, j.attempts, j.provider_job_id;
end $$;

-- Same signature as before, so its grants stay.
create or replace function app.ocr_claim(p_now timestamptz, p_lease_until timestamptz)
returns table (id uuid, asset_id uuid, teacher_id uuid, attempts int, provider_job_id text)
language sql security definer set search_path = public, pg_temp as $$
  select * from app.ocr_claim(p_now, p_lease_until, true)
$$;

-- The worker that runs on the server. It can act for any teacher, as reading files needs, and unlike npa_app it
-- cannot make a session, look up or set a password, or act for an admin or a student. `npa-migrate` sets its
-- password; without one nobody signs in as it. Roles are cluster-wide, so creation must be idempotent.
do $$ begin
  if to_regrole('npa_reader') is null then create role npa_reader login noinherit; end if;
end $$;
grant npa_teacher to npa_reader;
grant usage on schema public, app to npa_reader;
revoke execute on function app.ocr_claim(timestamptz, timestamptz, boolean) from public;
grant execute on function
  app.ocr_claim(timestamptz, timestamptz, boolean),
  app.ocr_finish(uuid, int, text, text, timestamptz, timestamptz)
  to npa_app, npa_reader;
