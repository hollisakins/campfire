import type { SupabaseClient } from '@supabase/supabase-js';
import { Breadcrumbs } from '@/components/ui/Breadcrumbs';
import { formatBytes, releaseLabel, type ReleaseName } from '@/lib/dr-releases';
import { archivePool, PUBLIC_ROOT } from '@/lib/layout';

interface ImageRow {
  tile: string;
  filter: string;
  pixel_scale: string;
  extension: string;
  epoch: string | null;
  file_path: string;
}

interface ManifestRow {
  storage_key: string;
  archive_key: string | null;
  size_bytes: number | null;
  byte_state: string;
}

/** The mosaic's images in the order a reader expects them. */
const EXTENSION_ORDER = ['sci', 'err', 'wht', 'exp', 'srcmask'];

/**
 * The mosaics of an imaging release: one row per tile, filter and pixel
 * scale, with a link to each image. Static: read from the release's mosaic
 * index and file list (both readable signed out for a published release),
 * every link to the file's public address.
 */
export async function ImagingBrowser({
  supabase, release,
}: {
  supabase: SupabaseClient;
  release: ReleaseName & { tag: string };
}) {
  const [images, manifest] = await Promise.all([
    supabase
      .from('dr_nircam_images')
      .select('tile, filter, pixel_scale, extension, epoch, file_path')
      .eq('tag', release.tag)
      .limit(5000),
    supabase
      .from('dr_manifest')
      .select('storage_key, archive_key, size_bytes, byte_state')
      .eq('tag', release.tag)
      .eq('product_type', 'nircam_mosaic')
      .limit(5000),
  ]);
  if (images.error) throw new Error(`mosaic index failed: ${images.error.message}`);
  if (manifest.error) throw new Error(`file list failed: ${manifest.error.message}`);

  const fileOf = new Map(((manifest.data as ManifestRow[] | null) ?? []).map((m) => [m.storage_key, m]));
  const groups = new Map<string, { row: ImageRow; files: { extension: string; href: string | null; size: number | null }[] }>();
  for (const row of (images.data as ImageRow[] | null) ?? []) {
    const key = [row.tile, row.filter, row.pixel_scale, row.epoch ?? ''].join('|');
    const file = fileOf.get(row.file_path);
    const servable = file?.archive_key && archivePool(file.archive_key) === PUBLIC_ROOT && ['copied', 'stamped'].includes(file.byte_state);
    const group = groups.get(key) ?? { row, files: [] };
    group.files.push({
      extension: row.extension,
      href: servable ? `/api/dr/file/${file!.archive_key!.split('/').map(encodeURIComponent).join('/')}` : null,
      size: file?.size_bytes ?? null,
    });
    groups.set(key, group);
  }
  const rank = (e: string) => (EXTENSION_ORDER.includes(e) ? EXTENSION_ORDER.indexOf(e) : EXTENSION_ORDER.length);
  const rows = [...groups.values()].sort((a, b) =>
    a.row.tile.localeCompare(b.row.tile) || a.row.filter.localeCompare(b.row.filter) || a.row.pixel_scale.localeCompare(b.row.pixel_scale));
  const hasEpochs = rows.some((g) => g.row.epoch);

  return (
    <div className="container mx-auto px-4 py-8">
      <Breadcrumbs
        items={[
          { label: 'CAMPFIRE', href: '/' },
          { label: 'Releases', href: '/releases' },
          { label: release.tag, href: `/releases/${encodeURIComponent(release.tag)}` },
          { label: 'Mosaics' },
        ]}
        className="mb-6"
      />
      <h1 className="mb-6 text-2xl font-bold text-text-primary">{releaseLabel(release)}</h1>
      <div className="overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-sm">
          <thead className="bg-surface-2 text-left text-xs uppercase tracking-wider text-text-secondary">
            <tr>
              <th className="px-4 py-2">Tile</th>
              <th className="px-4 py-2">Filter</th>
              <th className="px-4 py-2">Pixel scale</th>
              {hasEpochs && <th className="px-4 py-2">Epoch</th>}
              <th className="px-4 py-2">Images</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map(({ row, files }) => (
              <tr key={[row.tile, row.filter, row.pixel_scale, row.epoch ?? ''].join('|')}>
                <td className="px-4 py-2 font-mono text-text-primary">{row.tile}</td>
                <td className="px-4 py-2 font-mono uppercase text-text-primary">{row.filter}</td>
                <td className="px-4 py-2 text-text-secondary">{row.pixel_scale}</td>
                {hasEpochs && <td className="px-4 py-2 text-text-secondary">{row.epoch ?? ''}</td>}
                <td className="px-4 py-2">
                  <div className="flex flex-wrap gap-x-4 gap-y-1">
                    {[...files].sort((a, b) => rank(a.extension) - rank(b.extension)).map((f) =>
                      f.href ? (
                        <a key={f.extension} href={f.href} className="text-primary hover:underline">
                          {f.extension}
                          {f.size !== null && <span className="ml-1 text-xs text-text-tertiary">{formatBytes(f.size)}</span>}
                        </a>
                      ) : (
                        <span key={f.extension} className="text-text-tertiary">{f.extension}</span>
                      ),
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
