// Stand-ins for the app contexts / hooks the plot components read, and for
// next/dynamic (the default export).
import React, { useEffect, useState, type ComponentType } from 'react';

const prefs = {
  spectrumPreferences: { fluxUnit: 'fnu', colorscale2D: 'Viridis', snrMin: -5, snrMax: 15 },
  accentColorHex: '#2563eb',
};
export const usePreferences = () => prefs;
const theme = { resolvedTheme: 'light' };
export const useTheme = () => theme;
const noLines = { data: undefined };
export const useObjectLinesQuery = () => noLines;
export const useDrTag = () => null;

export default function dynamic<P extends object>(
  loader: () => Promise<ComponentType<P>>,
  opts?: { loading?: ComponentType },
) {
  return function Dynamic(props: P) {
    const [C, setC] = useState<ComponentType<P> | null>(null);
    useEffect(() => { void loader().then(c => setC(() => c)); }, []);
    if (!C) return opts?.loading ? <opts.loading /> : null;
    return <C {...props} />;
  };
}
