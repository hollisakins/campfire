// Mounts the real plot components against synthetic data (see README.md).
import React, { useState } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { SpectrumPlot } from '@/components/spectra/SpectrumPlot';
import { MultiSpectrumViewer } from '@/components/spectra/MultiSpectrumViewer';
import { Z_TRUE } from './synthetic';
import { CoverageHarness, mockExpmapRoute } from './coverage';
import { IFU_PATH, mockCubeRoute } from './ifu';

const params = new URLSearchParams(location.search);
const view = params.get('view') ?? 'single';
const queryClient = new QueryClient();
if (view === 'coverage') mockExpmapRoute(Number(params.get('delay') ?? 0));
if (view === 'ifu') mockCubeRoute(Number(params.get('cubeDelay') ?? 0));

function App() {
  const [path, setPath] = useState(view === 'ifu' ? IFU_PATH : 'obj1_prism');
  const [hidden, setHidden] = useState(false);
  if (view === 'coverage') return <CoverageHarness />;
  if (view === 'multi') {
    return (
      <>
        <button id="toggle-source" onClick={() => setHidden(h => !h)}>toggle second source</button>
        <MultiSpectrumViewer
          grating="PRISM"
          redshift={Z_TRUE}
          sources={[
            { fitsPath: 'obj1_prism', label: 'PRISM a', color: '#2563eb', visible: true },
            { fitsPath: 'obj2_prism', label: 'PRISM b', color: '#dc2626', visible: !hidden },
          ]}
        />
      </>
    );
  }
  return (
    <>
      <button id="next-spectrum" onClick={() => setPath(p => (p === 'obj1_prism' ? (view === 'ifu' ? IFU_PATH : 'obj2_g395m') : 'obj1_prism'))}>
        next spectrum
      </button>
      <SpectrumPlot
        fitsPath={path}
        grating={path.includes('g395') ? 'G395M' : 'PRISM'}
        initialRedshift={Z_TRUE}
        inspectionMode={view === 'inspect'}
      />
    </>
  );
}

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={queryClient}><App /></QueryClientProvider>,
);
