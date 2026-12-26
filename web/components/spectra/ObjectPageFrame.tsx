import Link from 'next/link';
import { Breadcrumbs } from '@/components/ui/Breadcrumbs';
import { ReturnToMapButton } from '@/components/map/ReturnToMapButton';
import { ObjectNavigation } from '@/components/spectra/ObjectNavigation';
import { listQuery } from '@/lib/sources/same-page';
import type { CatalogSource } from '@/lib/sources/source';
import { parseSortingFromURL } from '@/lib/utils/url-params';

/**
 * What surrounds an object page in every catalog (live, a release, a
 * snapshot): the breadcrumbs with the version control, the way back to the
 * list and the map, and the previous / next object. The list's own query
 * (filters, sort, page, view) rides on the address and goes back unchanged.
 */
export function ObjectPageFrame({ source, objectName, searchParams, children }: {
  source: CatalogSource;
  objectName: string;
  searchParams: Record<string, string | string[] | undefined>;
  children: React.ReactNode;
}) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(searchParams)) {
    if (value) params.set(key, Array.isArray(value) ? value.join(',') : value);
  }
  const filterStr = listQuery(params);
  const backHref = `${source.base}${filterStr ? `?${filterStr}` : ''}`;
  const { sortColumn, sortDirection } = parseSortingFromURL(new URLSearchParams(filterStr), 'objects');

  return (
    <div className="container mx-auto px-4 py-8">
      <Breadcrumbs
        items={[
          { label: 'CAMPFIRE', href: '/' },
          ...(source.tag ? [
            { label: 'Releases', href: '/releases' },
            { label: source.tag, href: `/releases/${encodeURIComponent(source.tag)}` },
          ] : []),
          { label: 'Objects', href: backHref },
          { label: objectName },
        ]}
        className="mb-3"
      />
      <div className="flex items-center justify-between mb-6">
        <div className="flex items-center gap-4">
          <Link href={backHref} className="text-sm text-primary hover:text-primary-hover flex items-center gap-1">
            &larr; Back to List
          </Link>
          <ReturnToMapButton />
        </div>
        <ObjectNavigation targetId={objectName} sortColumn={sortColumn} sortDirection={sortDirection} filterStr={filterStr} />
      </div>
      {children}
    </div>
  );
}
