SET lock_timeout = '5s';
SET statement_timeout = '60s';

-- jwst_version -> cal_version: the column holds the version of the calibration
-- software, whichever telescope's (the jwst package, hstcal, ...). A rename is
-- not declarative (pg-delta would drop and re-add the column), so it is written
-- here; the function bodies and comments that name it follow in the next
-- migration. A view's own column keeps its name through a rename of the table
-- column it reads, so the catalog view that exposes it is renamed too (the
-- next migration rebuilds mv_observations_overview).
ALTER TABLE public.spectra RENAME COLUMN jwst_version TO cal_version;
ALTER TABLE public.deployments RENAME COLUMN jwst_version TO cal_version;
ALTER TABLE public.dr_spectra RENAME COLUMN jwst_version TO cal_version;
ALTER VIEW catalog.spectra RENAME COLUMN jwst_version TO cal_version;
