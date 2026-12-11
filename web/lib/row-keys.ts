/**
 * The boundary between the database's key names and the app's row types,
 * while the app follows the rename of `<thing>_id` to the integer key.
 *
 * The database (tables, RPC rows, JSON payloads) names the object, target and
 * spectrum keys `object_id`, `target_id` and `spectrum_id`. Those spellings
 * used to be the text names on the same rows, so during the rename the app's
 * row types hold the keys under temporary names (`object_key_tmp`,
 * `target_key_tmp`, `spectrum_key_tmp`): a leftover `.object_id` on an app
 * row is then a compile error, resolved by what the value means.
 *
 * Rows come in through `*FromDb` (database row → app row) and go out through
 * `*ToDb` (app row → API response with the database's names). Once the app
 * compiles, the temporary names become the final ones and these helpers
 * collapse to passthroughs.
 */

/** A row with the object key under its database name. */
export type WithObjectId<T extends { object_key_tmp: number }> = Omit<T, 'object_key_tmp'> & { object_id: number };
/** A row with the target key under its database name. */
export type WithTargetId<T extends { target_key_tmp: number }> = Omit<T, 'target_key_tmp'> & { target_id: number };
/** A row with the spectrum key under its database name. */
export type WithSpectrumId<T extends { spectrum_key_tmp: number }> = Omit<T, 'spectrum_key_tmp'> & { spectrum_id: number };

export function objectFromDb<T extends { object_id: number }>(row: T): Omit<T, 'object_id'> & { object_key_tmp: number } {
  const { object_id, ...rest } = row;
  return { ...rest, object_key_tmp: object_id };
}

export function targetFromDb<T extends { target_id: number }>(row: T): Omit<T, 'target_id'> & { target_key_tmp: number } {
  const { target_id, ...rest } = row;
  return { ...rest, target_key_tmp: target_id };
}

export function spectrumFromDb<T extends { spectrum_id: number }>(row: T): Omit<T, 'spectrum_id'> & { spectrum_key_tmp: number } {
  const { spectrum_id, ...rest } = row;
  return { ...rest, spectrum_key_tmp: spectrum_id };
}

export function objectToDb<T extends { object_key_tmp: number }>(row: T): Omit<T, 'object_key_tmp'> & { object_id: number } {
  const { object_key_tmp, ...rest } = row;
  return { ...rest, object_id: object_key_tmp };
}

export function targetToDb<T extends { target_key_tmp: number }>(row: T): Omit<T, 'target_key_tmp'> & { target_id: number } {
  const { target_key_tmp, ...rest } = row;
  return { ...rest, target_id: target_key_tmp };
}

export function spectrumToDb<T extends { spectrum_key_tmp: number }>(row: T): Omit<T, 'spectrum_key_tmp'> & { spectrum_id: number } {
  const { spectrum_key_tmp, ...rest } = row;
  return { ...rest, spectrum_id: spectrum_key_tmp };
}
