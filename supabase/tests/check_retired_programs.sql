-- Guard: the live programs overview lists active programs only.
--
-- `campfire config retire programs <slug>` (the second half of a rename) sets
-- programs.retired_at. mv_programs_overview, and get_programs_overview's live
-- branch on top of it, skip retired programs, so an old name doesn't linger
-- on /programs with nothing behind it. `config retire --undo` clears
-- retired_at, and the program comes back on the next refresh.
--
-- Run locally:
--   eval "$(supabase status -o env | grep '^DB_URL=')"
--   psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_retired_programs.sql
BEGIN;

INSERT INTO programs (program_slug, program_name, is_public, retired_at) VALUES
  ('zzz_rp_live', 'RP live', true, NULL),
  ('zzz_rp_retired', 'RP retired', true, now()),
  ('zzz_rp_back', 'RP back', true, now());

-- 1. Active listed, retired not.
REFRESH MATERIALIZED VIEW mv_programs_overview;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM get_programs_overview() WHERE program_slug = 'zzz_rp_live') THEN
    RAISE EXCEPTION 'active program missing from get_programs_overview';
  END IF;
  IF EXISTS (SELECT 1 FROM get_programs_overview() WHERE program_slug IN ('zzz_rp_retired', 'zzz_rp_back')) THEN
    RAISE EXCEPTION 'retired program listed by get_programs_overview';
  END IF;
END $$;

-- 2. Reactivated (config retire --undo) comes back; retiring the live one hides it.
UPDATE programs SET retired_at = NULL WHERE program_slug = 'zzz_rp_back';
UPDATE programs SET retired_at = now() WHERE program_slug = 'zzz_rp_live';
REFRESH MATERIALIZED VIEW mv_programs_overview;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM get_programs_overview() WHERE program_slug = 'zzz_rp_back') THEN
    RAISE EXCEPTION 'reactivated program missing from get_programs_overview';
  END IF;
  IF EXISTS (SELECT 1 FROM get_programs_overview() WHERE program_slug IN ('zzz_rp_live', 'zzz_rp_retired')) THEN
    RAISE EXCEPTION 'retired program listed after refresh';
  END IF;
END $$;

SELECT 'check_retired_programs: ok' AS result;

ROLLBACK;
