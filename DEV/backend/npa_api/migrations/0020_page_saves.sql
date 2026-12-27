-- The last save of the questions accepted from each open page: page number to save number.
-- A save that arrives after a newer one of the same page is not written.
-- shortcut: one small entry per page load that edited the draft, drop old ones if a test ever holds thousands.
alter table tests add column page_saves jsonb not null default '{}';
