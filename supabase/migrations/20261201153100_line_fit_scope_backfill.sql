SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- #730: realign line_fits.program_slug / observation with the parent spectrum.
-- JADES fits were stamped with the retired private slug jades_inprep by a
-- deploy from a pre-merge summary, hiding them from non-admins. Production was
-- relabeled by hand on 2026-12-01, so this is a no-op there; it fixes any
-- other database built from the chain. From now on
-- sync_line_fit_spectrum_scope keeps the columns in step.
-- (line_fits is ~16k rows; the no-bulk-backfill rule covers spectra, objects
-- and storage_objects.)
UPDATE public.line_fits f
   SET program_slug = s.program_slug,
       observation  = s.observation
  FROM public.spectra s
 WHERE s.id = f.spectrum_id
   AND (f.program_slug IS DISTINCT FROM s.program_slug
        OR f.observation IS DISTINCT FROM s.observation);
