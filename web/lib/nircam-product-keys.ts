/**
 * The mosaic↔thumbnail key contract (NIRCam data products table).
 *
 * A mosaic's thumbnail is registered as `<base>_thumb.png` beside it, where
 * `<base>` is the mosaic file_path minus its `_<ext>.fits[.gz]` suffix.
 * Both sides reduce to that shared base: the server action keys its presigned
 * thumbnail map with `thumbnailBase(storage_key)`, and the table looks a row
 * up via `mosaicBase(row)`. Keep the two in lockstep — production mosaics are
 * gzipped FITS (`_sci.fits.gz`), so the matcher accepts both endings.
 */

/** file_path minus `_<ext>.fits[.gz]`, or null if the suffix doesn't match. */
export function mosaicBase(row: { file_path: string; extension: string }): string | null {
  for (const suffix of [`_${row.extension}.fits.gz`, `_${row.extension}.fits`]) {
    if (row.file_path.endsWith(suffix)) {
      return row.file_path.slice(0, -suffix.length);
    }
  }
  return null;
}

/** Registered thumbnail storage key minus `_thumb.png`. */
export function thumbnailBase(storageKey: string): string {
  return storageKey.replace(/_thumb\.png$/, '');
}

/** Registered quick-look storage key minus `_quicklook.png` (the popup
 *  rendition of the thumbnail pair; same base as the mosaic + thumb). */
export function quicklookBase(storageKey: string): string {
  return storageKey.replace(/_quicklook\.png$/, '');
}

/** Registered manifest storage key minus `_manifest.json` (the mosaic's
 *  manifest: what it was built from; same base as the mosaic). */
export function manifestBase(storageKey: string): string {
  return storageKey.replace(/_manifest\.json$/, '');
}

/** The catalog's own filename, from its copy's storage key
 *  (`.../astrom_cat_<name>`). */
export function alignCatalogName(storageKey: string): string {
  // astrom_cat_<12 hex of the content hash>_<catalog filename>; older copies carry no hash
  return storageKey.slice(storageKey.lastIndexOf('/') + 1).replace(/^astrom_cat_(?:[0-9a-f]{12}_)?/, '');
}

/** Key of a filter's exposure-map plot in the field page's plot map. A filter
 *  is an (instrument, filter) pair, so the instrument is part of the key. */
export function expmapPlotKey(instrument: string, filter: string): string {
  return `${instrument}/${filter}`;
}

/** Address of a live mosaic's list of exposures (api/imaging/mosaic-inputs). An
 *  epoch that is the full mosaic under another name has a list of its own. */
export function mosaicInputsHref(m: { instrument: string; field: string; tile: string | null; filter: string; pixel_scale: string | null; epoch?: string }): string {
  const q = new URLSearchParams({ instrument: m.instrument, field: m.field, tile: m.tile ?? '', filter: m.filter, pixel_scale: m.pixel_scale ?? '' });
  if (m.epoch) q.set('epoch', m.epoch);
  return `/api/imaging/mosaic-inputs?${q}`;
}
