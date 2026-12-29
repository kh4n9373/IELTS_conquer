-- An answer changed outside the Questions step (typed on the key page, imported or scanned), so that an older
-- answer of that step cannot replace it. Empty once the Questions step has written a newer one.
-- `corrected_page` and `corrected_number` say which open page typed it and when, in that page's own count.
alter table tests add column key_revision int not null default 0;  -- goes up with each such change
alter table keys.answer_key_items
  add column corrected_revision int,
  add column corrected_page bigint,
  add column corrected_number int;
