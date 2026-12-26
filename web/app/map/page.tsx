import { mapSource } from '@/lib/server/newest-release';
import { MapView, type MapSearchParams } from './MapView';

export const dynamic = 'force-dynamic';

export default async function MapPage({ searchParams }: { searchParams: Promise<MapSearchParams> }) {
  return <MapView source={await mapSource()} searchParams={await searchParams} />;
}
