// Stand-in for lib/sources/client: the live catalog, without Next's router or auth.
import { LIVE_SOURCE } from '@/lib/sources/source';

export const useCatalogSource = () => LIVE_SOURCE;
