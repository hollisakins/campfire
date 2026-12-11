SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- Fill the pointings table from observations.pointings for the observations
-- that exist; the triggers keep it in step from here on. observations is a
-- small table (one row per observation). Safe to run again.
DELETE FROM public.pointings;

INSERT INTO public.pointings
SELECT p.*
FROM public.observations o
CROSS JOIN LATERAL public.pointings_from_jsonb(o.name, o.pointings) p
WHERE o.pointings IS NOT NULL;
