SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- A list with members could not be deleted: the cascade fires the membership
-- audit trigger once the list row is gone, and its 'remove' row then failed
-- list_audit_log's foreign key, and the delete with it. The trigger no longer
-- logs a removal whose list is gone (the log is deleted with the list); it
-- still bumps objects.updated_at, so mirrors learn of the lost tag.

SET local check_function_bodies = off;

CREATE OR REPLACE FUNCTION public.log_list_membership_change()
  RETURNS TRIGGER
  LANGUAGE plpgsql
  SECURITY DEFINER
  AS $function$
DECLARE
    v_object_id integer;
    v_user_id uuid := COALESCE(
        auth.uid(),
        NULLIF(current_setting('campfire.list_actor', true), '')::uuid);
BEGIN
    IF TG_OP = 'INSERT' THEN
        v_object_id := NEW.object_id;
        INSERT INTO list_audit_log (list_id, object_id, user_id, action, ra, dec)
        VALUES (NEW.list_id, NEW.object_id, v_user_id, 'add', NEW.ra, NEW.dec);
    ELSIF TG_OP = 'DELETE' THEN
        v_object_id := OLD.object_id;
        INSERT INTO list_audit_log (list_id, object_id, user_id, action, ra, dec)
        SELECT OLD.list_id, OLD.object_id, v_user_id, 'remove', OLD.ra, OLD.dec
        WHERE EXISTS (SELECT 1 FROM object_lists WHERE id = OLD.list_id);
    END IF;

    -- Bump objects.updated_at so incremental sync picks up tag changes
    UPDATE objects SET updated_at = NOW() WHERE object_id = v_object_id;

    IF TG_OP = 'INSERT' THEN
        RETURN NEW;
    ELSIF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NULL;
END;
$function$;
