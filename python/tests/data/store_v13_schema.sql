-- The local mirror (meta/campfire.db) at schema version 13, as db/store.py created it
-- before the rename to <thing>_id keys / <thing>_name names: the input of the rebuild test.
CREATE TABLE IF NOT EXISTS _meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS objects (
    id INTEGER PRIMARY KEY,
    object_id TEXT UNIQUE NOT NULL,
    field TEXT,
    ra REAL,
    dec REAL,
    n_targets INTEGER DEFAULT 0,
    n_spectra INTEGER DEFAULT 0,
    programs TEXT,
    gratings TEXT,
    observations TEXT,
    member_target_ids TEXT,
    max_snr REAL,
    max_exposure_time REAL,
    redshift REAL,
    redshift_auto REAL,
    redshift_inspected REAL,
    redshift_quality INTEGER DEFAULT 0,
    last_inspected_at TEXT,
    last_inspected_by TEXT,
    last_data_change_at TEXT,
    staleness_reason TEXT,
    needs_review INTEGER DEFAULT 0,
    version INTEGER,
    is_active INTEGER DEFAULT 1,
    has_photometry INTEGER DEFAULT 0,
    photo_z REAL,
    photo_z_err_lo REAL,
    photo_z_err_hi REAL,
    created_at TEXT,
    updated_at TEXT,
    _synced_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_objects_object_id ON objects(object_id);
CREATE INDEX IF NOT EXISTS idx_objects_field ON objects(field);
CREATE INDEX IF NOT EXISTS idx_objects_redshift ON objects(redshift);
CREATE INDEX IF NOT EXISTS idx_objects_redshift_quality ON objects(redshift_quality);
CREATE INDEX IF NOT EXISTS idx_objects_is_active ON objects(is_active);

-- spectra: science metadata only. File keys, hashes, sizes, and local-download
-- bookkeeping live in storage_objects (the single download/availability layer),
-- joined on spectrum_id. query_spectra/get_spectrum surface fits_path/local_path/
-- file_hash via that join for backward compatibility.
CREATE TABLE IF NOT EXISTS spectra (
    id INTEGER PRIMARY KEY,
    spectrum_id TEXT UNIQUE NOT NULL,
    target_id TEXT,
    object_id TEXT,
    grating TEXT NOT NULL,
    filter TEXT,
    science_hash TEXT,
    signal_to_noise REAL,
    exposure_time REAL,
    cfpipe_version TEXT,
    crds_context TEXT,
    jwst_version TEXT,
    date_obs TEXT,
    reduced_at TEXT,
    redshift_auto REAL,
    dq_flags INTEGER DEFAULT 0,
    program_slug TEXT,
    observation TEXT,
    field TEXT,
    created_at TEXT,
    updated_at TEXT,
    _synced_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_spectra_spectrum_id ON spectra(spectrum_id);
CREATE INDEX IF NOT EXISTS idx_spectra_target_id ON spectra(target_id);
CREATE INDEX IF NOT EXISTS idx_spectra_object_id ON spectra(object_id);
CREATE INDEX IF NOT EXISTS idx_spectra_observation ON spectra(observation);
CREATE INDEX IF NOT EXISTS idx_spectra_grating ON spectra(grating);
CREATE INDEX IF NOT EXISTS idx_spectra_filter ON spectra(filter);
CREATE INDEX IF NOT EXISTS idx_spectra_dq_flags ON spectra(dq_flags) WHERE dq_flags != 0;
CREATE INDEX IF NOT EXISTS idx_spectra_crds_context ON spectra(crds_context);
CREATE INDEX IF NOT EXISTS idx_spectra_cfpipe_version ON spectra(cfpipe_version);

-- storage_objects: local mirror of the server registry (epic #210). The single
-- local↔cloud availability layer for every product type and BOTH transfer
-- directions. Server columns mirror /api/v1/sync/storage (content_hash is the
-- server's authoritative whole-file hash; sci_dq_hash the science-only NIRCam
-- identity). The local_* columns track what's materialized on disk (pull side);
-- the pushed_* columns track what this machine last confirmed in the cloud
-- (push side: pushed_identity is the content identity — sci_dq for NIRCam
-- exposures, whole-file otherwise — at last successful push, pushed_mtime/size
-- the file stat at that moment, giving the rsync-style skip-without-rehashing
-- fast path). Both families are preserved across metadata refreshes.
CREATE TABLE IF NOT EXISTS storage_objects (
    storage_key TEXT PRIMARY KEY,
    id INTEGER,
    backend TEXT,
    bucket TEXT,
    content_hash TEXT,
    sci_dq_hash TEXT,
    size_bytes INTEGER,
    content_type TEXT,
    product_type TEXT,
    instrument TEXT,
    status TEXT,
    observation TEXT,
    field TEXT,
    filter TEXT,
    spectrum_id TEXT,
    exposure_ref TEXT,
    deployment_id INTEGER,
    cfpipe_version TEXT,
    created_at TEXT,
    updated_at TEXT,
    local_path TEXT,
    local_file_hash TEXT,
    local_file_mtime REAL,
    local_file_size INTEGER,
    synced_at TEXT,
    pushed_identity TEXT,
    pushed_mtime REAL,
    pushed_size INTEGER,
    pushed_at TEXT,
    _synced_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_so_observation ON storage_objects(observation);
CREATE INDEX IF NOT EXISTS idx_so_product_type ON storage_objects(product_type);
CREATE INDEX IF NOT EXISTS idx_so_spectrum_id ON storage_objects(spectrum_id);
CREATE INDEX IF NOT EXISTS idx_so_obs_product ON storage_objects(observation, product_type);
CREATE INDEX IF NOT EXISTS idx_so_field_filter ON storage_objects(field, filter);

CREATE TABLE IF NOT EXISTS catalog_matches (
    id INTEGER PRIMARY KEY,
    object_id TEXT,
    field TEXT,
    catalog_name TEXT,
    catalog_id TEXT,
    match_distance_arcsec REAL,
    photometry TEXT,
    photo_z REAL,
    photo_z_err_lo REAL,
    photo_z_err_hi REAL,
    has_pz INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT,
    _synced_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_cm_object_id ON catalog_matches(object_id);

CREATE TABLE IF NOT EXISTS line_fits (
    spectrum_id INTEGER PRIMARY KEY,
    spectrum_name TEXT,
    target_id TEXT,
    grating TEXT,
    program_slug TEXT,
    observation TEXT,
    field TEXT,
    current_object_id TEXT,
    z_used REAL,
    z_source TEXT,
    z_quality INTEGER DEFAULT 0,
    object_id TEXT,
    object_version INTEGER,
    z_fit REAL,
    z_fit_err REAL,
    dv REAL,
    dv_err REAL,
    sigma_v REAL,
    sigma_v_err REAL,
    kin_source TEXT,
    n_lines INTEGER DEFAULT 0,
    n_detected INTEGER DEFAULT 0,
    n_broad INTEGER DEFAULT 0,
    chi2 REAL,
    dof INTEGER,
    lines TEXT,
    fit_version TEXT,
    cfpipe_version TEXT,
    f_lsf REAL,
    spectrum_hash TEXT,
    fitted_at TEXT,
    stale_redshift INTEGER DEFAULT 0,
    stale_spectrum INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT,
    _synced_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_lf_target_id ON line_fits(target_id);
CREATE INDEX IF NOT EXISTS idx_lf_observation ON line_fits(observation);

CREATE TABLE IF NOT EXISTS object_lists (
    id INTEGER PRIMARY KEY,
    slug TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    description TEXT,
    visibility TEXT DEFAULT 'private',
    is_system INTEGER DEFAULT 0,
    member_count INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS object_list_memberships (
    object_id TEXT NOT NULL,
    list_slug TEXT NOT NULL,
    PRIMARY KEY (object_id, list_slug)
);

CREATE INDEX IF NOT EXISTS idx_olm_list_slug ON object_list_memberships(list_slug);

CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    observation TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    files_downloaded INTEGER DEFAULT 0,
    files_skipped INTEGER DEFAULT 0,
    bytes_downloaded INTEGER DEFAULT 0,
    status TEXT DEFAULT 'in_progress'
);
