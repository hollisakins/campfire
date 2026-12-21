// Stand-in for lib/hooks/useSpectrumJson: synthetic payloads, no network.
// `?heatDelay=<ms>` delays the 2-D payload like the real 1-D-before-2-D load;
// `?fitDelay=<ms>` delays the zfit / line-fit sidecars.
import { useEffect, useState } from 'react';
import { spectrum as synthetic, redshiftFit, lineFit } from '../synthetic';
import { IFU_PATH, ifuSpectrum } from '../ifu';

const spectrum = (fitsPath: string) => (fitsPath === IFU_PATH ? ifuSpectrum() : synthetic(fitsPath));

const params = new URLSearchParams(location.search);
const heatDelay = Number(params.get('heatDelay') ?? 0);
const fitDelay = Number(params.get('fitDelay') ?? 0);

function useDelayed<T>(make: () => T, enabled: boolean, delay: number, key: string) {
  const [readyKey, setReadyKey] = useState<string | null>(null);
  useEffect(() => {
    if (!enabled || delay === 0) return;
    const t = setTimeout(() => setReadyKey(key), delay);
    return () => clearTimeout(t);
  }, [enabled, delay, key]);
  const data = enabled && (delay === 0 || readyKey === key) ? make() : undefined;
  return { data, isPending: data === undefined, isSuccess: data !== undefined, error: null, refetch: async () => {} };
}

const cache1d = new Map<string, object>();
function oneD(fitsPath: string) {
  let hit = cache1d.get(fitsPath);
  if (!hit) {
    const { snr_2d: _omit, ifu: _ifu, ...rest } = spectrum(fitsPath);
    cache1d.set(fitsPath, (hit = rest));
  }
  return hit;
}

export const useSpectrum1d = (fitsPath: string) => useDelayed(() => oneD(fitsPath), true, 0, fitsPath);
export const useSpectrumJson = (fitsPath: string, enabled = true) =>
  useDelayed(() => spectrum(fitsPath), enabled, heatDelay, fitsPath);
export const useRedshiftFit = (fitsPath: string, enabled = true) =>
  useDelayed(() => redshiftFit(fitsPath), enabled, fitDelay, fitsPath);
export const useLineFit = (fitsPath: string, enabled = true) =>
  useDelayed(() => lineFit(fitsPath), enabled, fitDelay, fitsPath);
const urls = { data: { has_zfit: true, has_lines: true }, isPending: false };
export const useSpectrumSidecarUrls = () => urls;
export const fullPayloadIsSeparate = () => true;
export const useSpectrumCacheTrim = () => {};
export const spectrum1dQueryOptions = (_client: unknown, fitsPath: string) => ({
  queryKey: ['spectrum-1d', fitsPath],
  queryFn: async () => spectrum(fitsPath),
  staleTime: Infinity,
});
const address = { key: 'live', route: (livePath: string) => livePath };
export const useSidecarAddress = () => address;
