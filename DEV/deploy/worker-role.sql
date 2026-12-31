-- The database role of the worker on the Mac. add-tunnel-user.sh runs this at each setup, as the owner, and a
-- migration makes the worker start again, which finds out when a right is missing here.
-- It can act for any teacher, as reading files needs. Unlike npa_app it cannot make a session, look up or set a
-- password, or act for an admin or a student.
do $$ begin
  if to_regrole('npa_worker') is null then create role npa_worker noinherit; end if;
end $$;
alter role npa_worker login;
grant npa_teacher to npa_worker;
grant usage on schema public, app to npa_worker;
grant execute on function
  app.ocr_claim(timestamptz, timestamptz),
  app.ocr_finish(uuid, int, text, text, timestamptz, timestamptz),
  app.explain_claim(timestamptz, timestamptz),
  app.explain_finish(uuid, int, text, text, timestamptz, timestamptz)
  to npa_worker;
