SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- objects.last_inspected_by becomes the inspector's name (added by the next
-- migration); the account id it held moves to last_inspected_by_uuid. A rename
-- is not declarative (pg-delta would drop and re-create the column).
ALTER TABLE public.objects RENAME COLUMN last_inspected_by TO last_inspected_by_uuid;
ALTER TABLE public.dr_objects RENAME COLUMN last_inspected_by TO last_inspected_by_uuid;
