-- Deleting comments (set_comment_deleted) and who a comment belongs to.
--
--   1. a comment is posted in one's own name only, and not as deleted;
--   2. its author or an admin deletes it, nobody else, and the row is kept
--      with who deleted it and when;
--   3. a deleted comment is read by admins only;
--   4. who deleted it or an admin restores it: an author cannot undo an
--      admin's deletion;
--   5. no other way to change or remove one: UPDATE and DELETE reach no row.
--
-- Run: psql "$DB_URL" -v ON_ERROR_STOP=1 -f supabase/tests/check_comment_deletion.sql
-- Everything is inside one rolled-back transaction.

BEGIN;

INSERT INTO programs (program_slug, program_name, is_public) VALUES ('zzz_cd', 'Comment Deletion Program', true);
INSERT INTO fields (field) VALUES ('zzz_cd_field');
INSERT INTO auth.users (id, email) VALUES
  ('00000000-0000-0000-0000-0000000000d1', 'zzz-cd-admin@test.invalid'),
  ('00000000-0000-0000-0000-0000000000d2', 'zzz-cd-author@test.invalid'),
  ('00000000-0000-0000-0000-0000000000d3', 'zzz-cd-other@test.invalid');
INSERT INTO user_profiles (user_id, username, full_name, is_admin, can_comment) VALUES
  ('00000000-0000-0000-0000-0000000000d1', 'zzz-cd-admin',  'ZZZ CD Admin',  true,  true),
  ('00000000-0000-0000-0000-0000000000d2', 'zzz-cd-author', 'ZZZ CD Author', false, true),
  ('00000000-0000-0000-0000-0000000000d3', 'zzz-cd-other',  'ZZZ CD Other',  false, true);
INSERT INTO objects (object_name, field, ra, dec, programs, has_published_spectrum) VALUES
  ('ZZZ-CD-OBJ', 'zzz_cd_field', 161.0, 3.0, ARRAY['zzz_cd'], true);

CREATE FUNCTION pg_temp.zzz_as(p_uid text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  PERFORM set_config('request.jwt.claims', json_build_object('sub', p_uid, 'role', 'authenticated')::text, true);
  SET LOCAL ROLE authenticated;
END $$;
-- comments of the fixture the current principal reads
CREATE FUNCTION pg_temp.zzz_read() RETURNS int LANGUAGE sql AS
  $$ SELECT count(*)::int FROM comments WHERE content = 'zzz cd note' $$;
-- true when the call is refused
CREATE FUNCTION pg_temp.zzz_refused(p_id int, p_deleted boolean) RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
  PERFORM public.set_comment_deleted(p_id, p_deleted);
  RETURN false;
EXCEPTION WHEN insufficient_privilege THEN
  RETURN true;
END $$;
GRANT EXECUTE ON FUNCTION pg_temp.zzz_as(text), pg_temp.zzz_read(), pg_temp.zzz_refused(int, boolean) TO authenticated;

DO $$
DECLARE
  admin  text := '00000000-0000-0000-0000-0000000000d1';
  author text := '00000000-0000-0000-0000-0000000000d2';
  other  text := '00000000-0000-0000-0000-0000000000d3';
  v_obj int; v_id int; n int; r record;
BEGIN
  SELECT object_id INTO v_obj FROM objects WHERE object_name = 'ZZZ-CD-OBJ';

  -- 1. posted in one's own name only, and not as deleted
  PERFORM pg_temp.zzz_as(other);
  BEGIN
    INSERT INTO comments (user_id, content, object_id) VALUES (author::uuid, 'zzz cd forged', v_obj);
    RAISE EXCEPTION 'a comment was posted in another user''s name';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    INSERT INTO comments (user_id, content, object_id, is_deleted) VALUES (other::uuid, 'zzz cd hidden', v_obj, true);
    RAISE EXCEPTION 'a comment was posted as already deleted';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  PERFORM pg_temp.zzz_as(author);
  INSERT INTO comments (user_id, content, object_id) VALUES (author::uuid, 'zzz cd note', v_obj);
  SELECT id INTO v_id FROM comments WHERE content = 'zzz cd note';

  -- 2. another reader sees it and cannot delete it; the author can
  PERFORM pg_temp.zzz_as(other);
  IF pg_temp.zzz_read() <> 1 THEN RAISE EXCEPTION 'another reader does not see the comment'; END IF;
  IF NOT pg_temp.zzz_refused(v_id, true) THEN RAISE EXCEPTION 'someone else deleted the comment'; END IF;

  -- 5. RLS leaves no other way, for the author either
  PERFORM pg_temp.zzz_as(author);
  UPDATE comments SET content = 'zzz cd edited' WHERE id = v_id;
  GET DIAGNOSTICS n = ROW_COUNT;
  IF n <> 0 THEN RAISE EXCEPTION 'a comment was changed with a plain UPDATE'; END IF;
  DELETE FROM comments WHERE id = v_id;
  GET DIAGNOSTICS n = ROW_COUNT;
  IF n <> 0 THEN RAISE EXCEPTION 'a comment was removed with a plain DELETE'; END IF;

  IF pg_temp.zzz_refused(v_id, true) THEN RAISE EXCEPTION 'the author cannot delete the comment'; END IF;

  -- 3. gone for its author and other readers, kept for admins
  IF pg_temp.zzz_read() <> 0 THEN RAISE EXCEPTION 'the author still reads the deleted comment'; END IF;
  PERFORM pg_temp.zzz_as(other);
  IF pg_temp.zzz_read() <> 0 THEN RAISE EXCEPTION 'a reader still reads the deleted comment'; END IF;
  IF NOT pg_temp.zzz_refused(v_id, false) THEN RAISE EXCEPTION 'someone else restored the comment'; END IF;
  PERFORM pg_temp.zzz_as(admin);
  SELECT is_deleted, deleted_by, deleted_at INTO r FROM comments WHERE id = v_id;
  IF r.is_deleted IS NOT TRUE OR r.deleted_by IS DISTINCT FROM author::uuid OR r.deleted_at IS NULL THEN
    RAISE EXCEPTION 'the deletion is not recorded: %', r;
  END IF;

  -- 4. the author undoes their own deletion, not an admin's
  PERFORM pg_temp.zzz_as(author);
  IF pg_temp.zzz_refused(v_id, false) THEN RAISE EXCEPTION 'the author cannot undo the deletion'; END IF;
  IF pg_temp.zzz_read() <> 1 THEN RAISE EXCEPTION 'the restored comment is not read'; END IF;
  PERFORM pg_temp.zzz_as(admin);
  IF pg_temp.zzz_refused(v_id, true) THEN RAISE EXCEPTION 'an admin cannot delete the comment'; END IF;
  PERFORM pg_temp.zzz_as(author);
  IF NOT pg_temp.zzz_refused(v_id, false) THEN RAISE EXCEPTION 'the author undid an admin''s deletion'; END IF;
  PERFORM pg_temp.zzz_as(admin);
  IF pg_temp.zzz_refused(v_id, false) THEN RAISE EXCEPTION 'an admin cannot restore the comment'; END IF;
  SELECT is_deleted, deleted_by, deleted_at INTO r FROM comments WHERE id = v_id;
  IF r.is_deleted OR r.deleted_by IS NOT NULL OR r.deleted_at IS NOT NULL THEN
    RAISE EXCEPTION 'the restored comment keeps its deletion: %', r;
  END IF;

  RESET ROLE;
  RAISE NOTICE 'OK: comments are posted in one''s own name, deleted by their author or an admin, kept, and restored by who deleted them or an admin.';
END $$;

ROLLBACK;
