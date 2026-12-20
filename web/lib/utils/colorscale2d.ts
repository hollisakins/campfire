/**
 * The 2-D panels' colormaps (the spectrum's 2-D S/N, an IFU cube's image) as
 * explicit stops, so a Plotly heatmap and a canvas painted by hand show the
 * same colors. Viridis, Cividis and Greys are Plotly's own stops
 * (plotly.js/src/components/colorscale/scales.js); Plasma, Inferno and Magma,
 * which Plotly lacks, are sampled from matplotlib.
 */

import type { Colorscale2D } from '@/lib/types';

export type ColorStops = Array<[number, string]>;

export const COLORSCALE_STOPS: Record<Colorscale2D, ColorStops> = {
  Viridis: [
    [0, '#440154'], [0.06274509803921569, '#48186a'],
    [0.12549019607843137, '#472d7b'], [0.18823529411764706, '#424086'],
    [0.25098039215686274, '#3b528b'], [0.3137254901960784, '#33638d'],
    [0.3764705882352941, '#2c728e'], [0.4392156862745098, '#26828e'],
    [0.5019607843137255, '#21918c'], [0.5647058823529412, '#1fa088'],
    [0.6274509803921569, '#28ae80'], [0.6901960784313725, '#3fbc73'],
    [0.7529411764705882, '#5ec962'], [0.8156862745098039, '#84d44b'],
    [0.8784313725490196, '#addc30'], [0.9411764705882353, '#d8e219'],
    [1, '#fde725'],
  ],
  Cividis: [
    [0.0, 'rgb(0,32,76)'], [0.058824, 'rgb(0,42,102)'],
    [0.117647, 'rgb(0,52,110)'], [0.176471, 'rgb(39,63,108)'],
    [0.235294, 'rgb(60,74,107)'], [0.294118, 'rgb(76,85,107)'],
    [0.352941, 'rgb(91,95,109)'], [0.411765, 'rgb(104,106,112)'],
    [0.470588, 'rgb(117,117,117)'], [0.529412, 'rgb(131,129,120)'],
    [0.588235, 'rgb(146,140,120)'], [0.647059, 'rgb(161,152,118)'],
    [0.705882, 'rgb(176,165,114)'], [0.764706, 'rgb(192,177,109)'],
    [0.823529, 'rgb(209,191,102)'], [0.882353, 'rgb(225,204,92)'],
    [0.941176, 'rgb(243,219,79)'], [1.0, 'rgb(255,233,69)'],
  ],
  Greys: [[0, 'rgb(0,0,0)'], [1, 'rgb(255,255,255)']],
  Plasma: [
    [0, '#0d0887'], [0.1, '#41049d'], [0.2, '#6a00a8'], [0.3, '#8f0da4'],
    [0.4, '#b12a90'], [0.5, '#cc4778'], [0.6, '#e16462'], [0.7, '#f2844b'],
    [0.8, '#fca636'], [0.9, '#fcce25'], [1, '#f0f921'],
  ],
  Inferno: [
    [0, '#000004'], [0.1, '#1b0c41'], [0.2, '#4a0c6b'], [0.3, '#781c6d'],
    [0.4, '#a52c60'], [0.5, '#cf4446'], [0.6, '#ed6925'], [0.7, '#fb9b06'],
    [0.8, '#f7d13d'], [0.9, '#fcffa4'], [1, '#fcffa4'],
  ],
  Magma: [
    [0, '#000004'], [0.1, '#180f3d'], [0.2, '#440f76'], [0.3, '#721f81'],
    [0.4, '#9e2f7f'], [0.5, '#cd4071'], [0.6, '#f1605d'], [0.7, '#fd9668'],
    [0.8, '#feca8d'], [0.9, '#fcfdbf'], [1, '#fcfdbf'],
  ],
};

function rgb(color: string): [number, number, number] {
  if (color.startsWith('#')) {
    const n = parseInt(color.slice(1), 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  const [r, g, b] = color.match(/\d+(\.\d+)?/g)!.map(Number);
  return [r!, g!, b!];
}

/** A colormap as `size` RGB entries, linear between its stops (as Plotly interpolates). */
export function colorscaleLut(name: Colorscale2D, size = 256): Uint8ClampedArray {
  const stops = COLORSCALE_STOPS[name].map(([t, c]) => [t, rgb(c)] as const);
  const out = new Uint8ClampedArray(size * 3);
  let k = 0;
  for (let i = 0; i < size; i++) {
    const t = i / (size - 1);
    while (k < stops.length - 2 && t > stops[k + 1]![0]) k++;
    const [t0, c0] = stops[k]!;
    const [t1, c1] = stops[k + 1]!;
    const f = t1 > t0 ? Math.min(1, Math.max(0, (t - t0) / (t1 - t0))) : 0;
    for (let j = 0; j < 3; j++) out[i * 3 + j] = c0[j]! + f * (c1[j]! - c0[j]!);
  }
  return out;
}
