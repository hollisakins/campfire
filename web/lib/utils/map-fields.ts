import type { FitsglDataset } from '@/lib/actions/map';

/** The fields that have a map (a `kind='field'` FitsGL dataset), by name. The
 *  first is the one the map opens on when its address names none. */
export function mapFields(datasets: readonly Pick<FitsglDataset, 'field' | 'kind'>[]): string[] {
  return [...new Set(datasets.filter((d) => d.kind === 'field').map((d) => d.field))].sort();
}
