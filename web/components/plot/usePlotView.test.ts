import { describe, expect, it } from 'vitest';
import { applyPlotView, captureRelayout, type PlotViewState } from './usePlotView';

const empty: PlotViewState = { axes: {} };

describe('captureRelayout', () => {
  it('reads the full range from the live layout, whatever the event shape', () => {
    const live = { xaxis: { range: [1, 2], autorange: false }, yaxis: { range: [0, 9] } };
    // Box zoom: both ends, both axes.
    expect(captureRelayout(empty, {
      'xaxis.range[0]': 1, 'xaxis.range[1]': 2, 'yaxis.range[0]': 0, 'yaxis.range[1]': 9,
    }, live).axes).toEqual({ xaxis: [1, 2], yaxis: [0, 9] });
    // Dragging one end of an axis names only that end.
    expect(captureRelayout(empty, { 'xaxis.range[1]': 2 }, live).axes).toEqual({ xaxis: [1, 2] });
    // Array form.
    expect(captureRelayout(empty, { 'xaxis.range': [1, 2] }, live).axes).toEqual({ xaxis: [1, 2] });
  });

  it('records a user autorange', () => {
    const live = { yaxis2: { range: [-3, 3], autorange: true } };
    expect(captureRelayout(empty, { 'yaxis2.autorange': true }, live).axes).toEqual({ yaxis2: 'auto' });
  });

  it('keeps modebar choices and ignores unrelated events', () => {
    expect(captureRelayout(empty, { dragmode: 'pan' }, {})).toEqual({ axes: {}, dragmode: 'pan' });
    expect(captureRelayout(empty, { autosize: true }, {})).toBe(empty);
    expect(captureRelayout(empty, { 'xaxis.showspikes': true }, { xaxis: { range: [1, 2] } })).toBe(empty);
  });
});

describe('applyPlotView', () => {
  const home = {
    xaxis: { range: [0.6, 5.3], title: { text: 'λ' } },
    yaxis: { range: [-1, 10], autorange: false },
    yaxis2: { range: [-10, 10] },
  };

  it('overlays the user ranges on a deep copy', () => {
    const out = applyPlotView(home, { axes: { xaxis: [1, 2], yaxis: 'auto', xaxis9: [0, 1] }, dragmode: 'pan' });
    expect(out.xaxis).toEqual({ range: [1, 2], autorange: false, title: { text: 'λ' } });
    expect(out.yaxis).toEqual({ autorange: true });
    expect(out.yaxis2).toEqual(home.yaxis2);
    expect((out as Record<string, unknown>).dragmode).toBe('pan');
    expect('xaxis9' in out).toBe(false);
    // Plotly mutates what it is given; the source must be untouched and unshared.
    expect(home.xaxis.range).toEqual([0.6, 5.3]);
    expect(out.yaxis2).not.toBe(home.yaxis2);
    expect(out.xaxis.title).not.toBe(home.xaxis.title);
  });
});
