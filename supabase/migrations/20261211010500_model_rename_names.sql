SET lock_timeout = '5s';
SET statement_timeout = '60s';

ALTER TABLE public.objects RENAME COLUMN object_id TO object_name;
ALTER TABLE public.dr_objects RENAME COLUMN object_id TO object_name;
ALTER TABLE public.targets RENAME COLUMN target_id TO target_name;
ALTER TABLE public.dr_targets RENAME COLUMN target_id TO target_name;
ALTER TABLE public.spectra RENAME COLUMN spectrum_id TO spectrum_name;
ALTER TABLE public.dr_spectra RENAME COLUMN spectrum_id TO spectrum_name;
ALTER TABLE public.spectra RENAME COLUMN target_id TO target_name;
ALTER TABLE public.dr_spectra RENAME COLUMN target_id TO target_name;
ALTER TABLE public.line_fits RENAME COLUMN object_id TO fit_object_name;
ALTER TABLE public.dr_line_fits RENAME COLUMN object_id TO fit_object_name;
ALTER TABLE public.shutters RENAME COLUMN object_id TO target_name;
ALTER TABLE public.dr_shutters RENAME COLUMN object_id TO target_name;
ALTER TABLE public.storage_objects RENAME COLUMN spectrum_id TO spectrum_name;
ALTER TABLE public.dr_manifest RENAME COLUMN spectrum_id TO spectrum_name;
ALTER TABLE public.deploy_events RENAME COLUMN spectrum_id TO spectrum_name;
