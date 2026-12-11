SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- The frozen objects table held the spectrum an automatic redshift is taken
-- from under its own name, derived at the freeze. The live table now stores
-- it (objects.redshift_auto_spectrum_id, next migration), and the frozen
-- column takes the live name so that it is a verbatim copy like the others.
ALTER TABLE public.dr_objects RENAME COLUMN z_source_spectrum_id TO redshift_auto_spectrum_id;
