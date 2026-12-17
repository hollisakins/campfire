// The coverage panel of a field's page against a synthetic field: two
// instruments, depth images built in the browser, and a field center a few
// arcseconds off the exposure maps' tangent point (as real fields are).
import React from 'react';
import { CoveragePanel } from '@/components/nircam/CoveragePanel';
import { parseFootprints, parseRegions } from '@/lib/expmap-depth';

const CRVAL: [number, number] = [150.1, 2.2];
const CENTER: [number, number] = [150.102, 2.201];
const N = 96, SCALE = 4;

function crc32(bytes: Uint8Array): number {
  let c = ~0;
  for (const b of bytes) { c ^= b; for (let k = 0; k < 8; k++) c = (c >>> 1) ^ (0xedb88320 & -(c & 1)); }
  return ~c >>> 0;
}
function chunk(type: string, body: Uint8Array): Uint8Array {
  const out = new Uint8Array(12 + body.length);
  const view = new DataView(out.buffer);
  view.setUint32(0, body.length);
  for (let i = 0; i < 4; i++) out[4 + i] = type.charCodeAt(i);
  out.set(body, 8);
  view.setUint32(8 + body.length, crc32(out.subarray(4, 8 + body.length)));
  return out;
}
/** A depth image as the pipeline writes it: seconds packed in RGB, rows north first. */
async function depthPng(peak: number): Promise<Uint8Array> {
  const raw = new Uint8Array(N * (1 + 3 * N));
  for (let r = 0; r < N; r++) {
    for (let c = 0; c < N; c++) {
      const inside = r > 12 && r < 84 && c > 16 && c < 80;
      const s = inside ? Math.round(peak * (c > 48 ? 1 : 0.4)) : 0;
      raw.set([s >> 16, (s >> 8) & 255, s & 255], r * (1 + 3 * N) + 1 + 3 * c);
    }
  }
  const idat = new Uint8Array(await new Response(new Blob([raw as BlobPart]).stream().pipeThrough(new CompressionStream('deflate'))).arrayBuffer());
  const ihdr = new Uint8Array(13);
  const view = new DataView(ihdr.buffer);
  view.setUint32(0, N); view.setUint32(4, N); ihdr.set([8, 2, 0, 0, 0], 8);
  const meta = JSON.stringify({ version: 1, unit: 's', crval: CRVAL, crpix: [N / 2 + 0.5, N / 2 + 0.5], scale_arcsec: SCALE, texp_max_s: peak });
  const text = new TextEncoder().encode(`campfire\0${meta}`);
  const parts = [new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr), chunk('tEXt', text), chunk('IDAT', idat), chunk('IEND', new Uint8Array(0))];
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) { out.set(p, at); at += p.length; }
  return out;
}

const PEAK: Record<string, number> = { 'cam_a/f115w': 3000, 'cam_a/f444w': 9000, 'cam_b/f814w': 1500 };

/** Answer the panel's requests for an exposure map; `delay` holds the image back. */
export function mockExpmapRoute(delay: number) {
  const real = window.fetch.bind(window);
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), location.href);
    if (url.pathname !== '/api/imaging/expmap') return real(input, init);
    if (url.searchParams.get('resolve')) return Response.json({ url: null });
    const peak = PEAK[`${url.searchParams.get('instrument')}/${url.searchParams.get('filter')}`];
    if (!peak) return new Response('', { status: 404 });
    if (delay) await new Promise((r) => setTimeout(r, delay));
    return new Response(new Blob([(await depthPng(peak)) as BlobPart], { type: 'image/png' }));
  };
}

const d = 0.05;
const footprints = parseFootprints({
  cam_a: { rings: [[[CRVAL[0] - d, CRVAL[1] - d], [CRVAL[0] + d, CRVAL[1] - d], [CRVAL[0] + d, CRVAL[1] + d], [CRVAL[0] - d, CRVAL[1] + d]]], texp_range_s: [1000, 9000] },
  cam_b: { rings: [[[CRVAL[0], CRVAL[1] - 2 * d], [CRVAL[0] + 2 * d, CRVAL[1]], [CRVAL[0], CRVAL[1] + 2 * d]]] },
});
const regions = parseRegions([{ name: 'Deep', center: CRVAL, radius_arcmin: 1 }]);

export function CoverageHarness() {
  return (
    <div style={{ width: 640 }} className="dark">
      {/* the harness compiles no Tailwind: the layout classes the panel stands on */}
      <style>{`.flex{display:flex}.flex-col{flex-direction:column}.flex-1{flex:1 1 0%}.flex-none{flex:none}.min-w-0{min-width:0}
        .w-full{width:100%}.relative{position:relative}.absolute{position:absolute}.inset-0{inset:0}.aspect-square{aspect-ratio:1/1}
        .w-\\[128px\\]{width:128px}.pointer-events-none{pointer-events:none}`}</style>
      <CoveragePanel
        field="synthetic" tag={null} center={CENTER} footprints={footprints} regions={regions}
        instruments={[
          { id: 'cam_a', label: 'Camera A', filters: ['f115w', 'f444w'] },
          { id: 'cam_b', label: 'Camera B', filters: ['f814w'] },
        ]}
      />
    </div>
  );
}
