// Drives the plot harness in headless Chrome and asserts the zoom behavior of
// the spectrum plots. Usage (from web/): `npm run plot-check [-- <filter>]`.
// PW_CHANNEL picks the browser (default 'chrome'; 'msedge' also works),
// PW_EXECUTABLE=<path> one that is not an installed Chrome;
// SHOTS=<dir> saves a screenshot at the end of each scenario.
import { createServer } from 'vite';
import { chromium } from 'playwright-core';
import { fileURLToPath } from 'url';

const filter = process.argv[2];
const server = await createServer({
  configFile: fileURLToPath(new URL('./vite.config.ts', import.meta.url)),
  server: { port: 0, strictPort: false },
  logLevel: 'error',
});
await server.listen();
const base = server.resolvedUrls.local[0];
const browser = await chromium.launch({
  headless: true,
  ...(process.env.PW_EXECUTABLE ? { executablePath: process.env.PW_EXECUTABLE } : { channel: process.env.PW_CHANNEL ?? 'chrome' }),
});

let page;
let failures = 0;
const fail = msg => { failures++; console.log(`    ✗ ${msg}`); };

/** Axis ranges of the main plot, from Plotly's computed layout. */
const ranges = () => page.evaluate(() => {
  const fl = document.querySelector('.js-plotly-plot')._fullLayout;
  const out = { dragmode: fl.dragmode };
  for (const k of Object.keys(fl)) {
    if (!/^[xy]axis\d*$/.test(k)) continue;
    const a = fl[k];
    out[k] = [...a.range];
    // Rest-frame overlay: its array ticks must cover the range in view.
    if (a.tickvals) out[`${k}.ticksInView`] = a.tickvals.filter(v => v >= a.range[0] && v <= a.range[1]).length;
  }
  return out;
});
const close = (a, b) => Math.abs(a - b) <= 1e-6 * Math.max(Math.abs(a), Math.abs(b), 1e-30);
const same = (r1, r2) => close(r1[0], r2[0]) && close(r1[1], r2[1]);
async function expectSame(label, before, axes) {
  const now = await ranges();
  for (const ax of axes) {
    if (!same(now[ax], before[ax])) fail(`${label}: ${ax} is [${now[ax]}], expected [${before[ax]}]`);
  }
  return now;
}
async function expectChanged(label, before, axes) {
  const now = await ranges();
  for (const ax of axes) if (same(now[ax], before[ax])) fail(`${label}: ${ax} did not change`);
  return now;
}

const settle = () => page.waitForTimeout(350);
async function drag(f0, f1, subplot = 'xy') {
  const b = await page.locator(`.nsewdrag.drag[data-subplot="${subplot}"]`).first().boundingBox();
  await page.mouse.move(b.x + f0[0] * b.width, b.y + f0[1] * b.height);
  await page.mouse.down();
  await page.mouse.move(b.x + f1[0] * b.width, b.y + f1[1] * b.height, { steps: 8 });
  await page.mouse.up();
  await settle();
}
const boxZoom = (subplot) => drag([0.25, 0.3], [0.5, 0.9], subplot);
async function dblclick(subplot = 'xy') {
  const b = await page.locator(`.nsewdrag.drag[data-subplot="${subplot}"]`).first().boundingBox();
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
  await page.mouse.down(); await page.mouse.up();
  await page.waitForTimeout(60);
  await page.mouse.down(); await page.mouse.up();
  await settle();
}
// The single-spectrum plot's controls: overlays in its toolbar (a chip and the
// Fits menu), the flux axis's settings on its label, the 2-D scale on its bar.
// The comparison plot keeps checkboxes and a unit toggle.
const axisMenu = async pick => {
  await page.getByRole('button', { name: 'Flux axis' }).first().click();
  await pick(page.getByRole('dialog', { name: 'Flux axis settings' }));
  await page.keyboard.press('Escape'); await settle();
};
const FITS = { Model: 'Redshift fit', Lines: 'Line fit' };
const toggle = async label => {
  const checkbox = page.locator('label', { hasText: label });
  if (await checkbox.count()) { await checkbox.first().click(); await settle(); return; }
  if (label === 'Emission lines') {
    await page.getByRole('button', { name: 'Line markers' }).first().click();
  } else if (FITS[label]) {
    await page.getByRole('button', { name: /^Fits/ }).first().click();
    await page.getByRole('menuitemcheckbox', { name: FITS[label] }).click();
    await page.keyboard.press('Escape');
  } else if (label === 'Auto-y') {
    await axisMenu(async d => {
      const auto = d.getByRole('radio', { name: 'Auto' });
      await ((await auto.getAttribute('aria-checked')) === 'true' ? d.getByRole('radio', { name: 'Full' }) : auto).click();
    });
  } else throw new Error(`no control ${label}`);
  await settle();
};
const unit = async u => {
  const button = page.locator('button', { hasText: new RegExp(`^${u}$`) });
  if (await button.count()) { await button.first().click(); await settle(); return; }
  await axisMenu(d => d.getByRole('radio', { name: u }).click());
};
const bin = async size => {
  await page.getByRole('button', { name: /^Bin/ }).first().click();
  await page.getByRole('radio', { name: String(size), exact: true }).click();
  await page.keyboard.press('Escape'); await settle();
};
const tool = async title => { await page.getByRole('button', { name: title, exact: true }).first().click(); await settle(); };
const fill = async (selector, v) => { await page.locator(selector).first().fill(String(v)); await settle(); };
const snrMin = async v => {
  await page.getByRole('slider', { name: '2-D scale (S/N)' }).first().click();
  await page.getByRole('spinbutton', { name: 'S/N minimum' }).fill(String(v));
  await page.keyboard.press('Escape'); await settle();
};

const X = ['xaxis', 'xaxis3'];
const XY = ['xaxis', 'xaxis3', 'yaxis'];

const scenarios = {
  'zoom survives every control': ['', async () => {
    await boxZoom();
    const zoomed = await expectChanged('box zoom', home, XY);
    await toggle('Emission lines'); await expectSame('emission lines on', zoomed, XY);
    await fill('input[type="range"]', 2.5); await expectSame('redshift slider', zoomed, XY);
    await toggle('Model'); await expectSame('model on', zoomed, XY);
    await toggle('Lines'); await expectSame('line fit on', zoomed, XY);
    await snrMin(-3); await expectSame('2D scale', zoomed, XY);
    await toggle('Model'); await expectSame('model off', zoomed, XY);
    // log y drops a y zoom (its range means something else), keeps x
    await axisMenu(d => d.getByRole('radio', { name: 'Log' }).click());
    const log = await expectSame('log y keeps x', zoomed, X);
    if (log.yaxis[1] > 3) fail(`log y: range [${log.yaxis}] is not in decades`);
    // Plotly's own minor ticks on a log axis with array ticks ran to ~500k marks (seconds a redraw)
    await toggle('Model');
    const minor = await page.evaluate(() => document.querySelector('.js-plotly-plot').querySelectorAll('path.ytick').length);
    if (minor > 500) fail(`log y draws ${minor} minor ticks`);
    await toggle('Model');
    await axisMenu(d => d.getByRole('radio', { name: 'Linear' }).click());
    await expectSame('back to linear', zoomed, X);
    const now = await ranges();
    if (now['xaxis3.ticksInView'] < 3) fail(`rest-frame axis has ${now['xaxis3.ticksInView']} ticks in view`);
  }],
  'zoom survives the late 2-D payload': ['?heatDelay=1500', async () => {
    await boxZoom();
    const zoomed = await ranges();
    await page.waitForTimeout(1800);
    if ((await page.evaluate(() => document.querySelector('.js-plotly-plot')._fullData[0].type)) !== 'heatmap') fail('heatmap did not land');
    await expectSame('heatmap landed', zoomed, XY);
    await dblclick(); await expectSame('double-click', home, XY);
  }],
  'double-click and Reset axes return home, repeatedly': ['', async () => {
    for (let i = 0; i < 3; i++) {
      await boxZoom(); await dblclick(); await expectSame(`double-click ${i + 1}`, home, XY);
    }
    await dblclick(); await expectSame('double-click at home', home, XY);
    await boxZoom(); await tool('Reset axes'); await expectSame('Reset axes', home, XY);
  }],
  'home follows the flux unit': ['', async () => {
    await boxZoom();
    const zoomed = await ranges();
    await unit('fλ');
    const flam = await expectSame('fλ keeps x', zoomed, X);
    if (same(flam.yaxis, zoomed.yaxis)) fail(`fλ: y kept the fν range [${flam.yaxis}]`);
    await boxZoom(); await dblclick();
    const reset = await expectSame('double-click in fλ', home, X);
    if (!same(reset.yaxis, flam.yaxis)) fail(`double-click in fλ: y is [${reset.yaxis}], expected [${flam.yaxis}]`);
  }],
  'home follows the model, a y-zoom does not': ['', async () => {
    await toggle('Model');
    const withModel = await expectChanged('model on', home, ['yaxis']);
    await boxZoom();
    const zoomed = await ranges();
    await toggle('Model'); await expectSame('model off while zoomed', zoomed, XY);
    await toggle('Model'); await dblclick(); await expectSame('double-click with model', withModel, XY);
  }],
  'Auto-y toggles y only': ['', async () => {
    await boxZoom();
    const zoomed = await ranges();
    await toggle('Auto-y');
    const full = await expectSame('auto-y off keeps x', zoomed, X);
    if (same(full.yaxis, zoomed.yaxis) || same(full.yaxis, home.yaxis)) fail('auto-y off: y is not the full autorange');
    await dblclick();
    const reset = await expectSame('double-click, auto-y off', home, X);
    if (!same(reset.yaxis, full.yaxis)) fail('double-click, auto-y off: y left the full autorange');
    await toggle('Auto-y'); await expectSame('auto-y on', home, XY);
  }],
  'binning keeps the zoom': ['', async () => {
    const flux = () => page.evaluate(() => {
      const t = document.querySelector('.js-plotly-plot')._fullData.find(d => d.name === 'Flux');
      return { n: t.x.length, first: t.x[0], last: t.x[t.x.length - 1], gaps: Array.from(t.y).filter(v => !Number.isFinite(v)).length };
    });
    const native = await flux();
    await unit('fλ'); await dblclick();
    const homeFlam = await ranges();
    await boxZoom();
    const zoomed = await ranges();
    const area = () => page.evaluate(() => { const { l, w } = document.querySelector('.js-plotly-plot')._fullLayout._size; return `${l}+${w}`; });
    const before = await area();
    await bin(4); await expectSame('4 px', zoomed, XY);
    const binned = await flux();
    if (await area() !== before) fail(`the plot area moved from ${before} to ${await area()} px`);
    if (!(binned.n > native.n / 4 && binned.n < native.n / 4 + 10)) fail(`${native.n} samples became ${binned.n}`);
    if (binned.first !== native.first || binned.last !== native.last) fail(`the spectrum now runs ${binned.first}–${binned.last} µm`);
    await bin(16); await expectSame('16 px', zoomed, XY);
    const wide = await flux(); // the gap is 5 samples
    if (native.gaps !== 1 || binned.gaps !== 1 || wide.gaps !== 1) fail(`gaps: ${native.gaps} native, ${binned.gaps} at 4 px, ${wide.gaps} at 16 px`);
    await dblclick(); await expectSame('double-click', homeFlam, X);
    await bin('Off'); await expectSame('off', homeFlam, XY);
    if (JSON.stringify(await flux()) !== JSON.stringify(native)) fail('Off is not the native spectrum');
  }],
  'pan mode sticks': ['', async () => {
    await boxZoom(); await tool('Pan');
    const zoomed = await ranges();
    await drag([0.7, 0.5], [0.3, 0.5]);
    const panned = await expectChanged('pan', zoomed, X);
    if (!same(panned.yaxis, zoomed.yaxis)) fail('horizontal pan moved y');
    await toggle('Model');
    const now = await expectSame('model on', panned, XY);
    if (now.dragmode !== 'pan') fail(`dragmode is ${now.dragmode} after a re-render`);
  }],
  'heatmap panel zoom': ['', async () => {
    await drag([0.25, 0.2], [0.5, 0.8], 'xy2');
    const zoomed = await expectChanged('box zoom in heatmap', home, ['xaxis', 'xaxis3', 'yaxis2', 'yaxis3']);
    await expectSame('spectrum y untouched', home, ['yaxis']);
    await toggle('Emission lines'); await expectSame('emission lines on', zoomed, ['xaxis', 'yaxis2', 'yaxis3']);
    await dblclick('xy2'); await expectSame('double-click', home, ['xaxis', 'xaxis3', 'yaxis', 'yaxis2', 'yaxis3']);
  }],
  'dragging one end of an axis': ['', async () => {
    const b = await page.locator('.edrag.drag[data-subplot="xy"]').boundingBox();
    await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2); await page.mouse.down();
    await page.mouse.move(b.x + b.width / 2 - 150, b.y + b.height / 2, { steps: 6 }); await page.mouse.up();
    await settle();
    const dragged = await expectChanged('drag the right end of x', home, X);
    await toggle('Model'); await expectSame('model on', dragged, X);
  }],
  'legend choices survive': ['', async () => {
    const visible = () => page.evaluate(() => document.querySelector('.js-plotly-plot')._fullData.find(t => t.name === '1σ error').visible);
    await page.locator('.legend .traces', { hasText: '1σ error' }).locator('.legendtoggle').click();
    await page.waitForTimeout(600);
    if ((await visible()) !== 'legendonly') fail('legend click did not hide the trace');
    await toggle('Model');
    if ((await visible()) !== 'legendonly') fail('hidden trace came back when the traces were rebuilt');
  }],
  'inspection shortcuts': ['?view=inspect', async () => {
    await boxZoom();
    const zoomed = await ranges();
    await page.keyboard.press('y'); await settle(); await expectSame('y keeps x', zoomed, X);
    await page.keyboard.press('y'); await settle();
    await page.keyboard.press('f'); await settle();
    const flam = await expectSame('f keeps x', zoomed, X);
    await dblclick();
    const reset = await expectSame('double-click', home, X);
    if (same(reset.yaxis, zoomed.yaxis)) fail(`double-click in fλ reset y to the fν range [${reset.yaxis}]`);
    if (same(reset.yaxis, flam.yaxis) && same(flam.yaxis, zoomed.yaxis)) fail('y never changed');
  }],
  'a new spectrum starts at its own home': ['', async () => {
    await boxZoom();
    await page.click('#next-spectrum'); await settle();
    const next = await ranges();
    if (!same(next.xaxis, [2.9, 5.2])) fail(`x is [${next.xaxis}] on the next spectrum`);
    await boxZoom(); await dblclick(); await expectSame('double-click', next, XY);
  }],
  'coverage panel: the view holds through layers and footprints': ['?view=coverage', async () => {
    const heat = () => page.waitForFunction(() => document.querySelector('.js-plotly-plot')._fullData[0]?.type === 'heatmap');
    await heat(); await settle();
    const whole = await ranges();
    await drag([0.4, 0.4], [0.6, 0.55]);                       // the panel drags to pan
    const panned = await expectChanged('pan', whole, ['xaxis', 'yaxis']);
    await page.locator('button', { hasText: /^F444W$/ }).click(); await heat(); await settle();
    await expectSame('another filter', panned, ['xaxis', 'yaxis']);
    await page.locator('button[aria-label="Camera B footprint"]').click(); await settle();
    await expectSame('footprint off', panned, ['xaxis', 'yaxis']);
    await page.locator('button', { hasText: /^Reset view$/ }).click(); await settle();
    await expectSame('Reset view', whole, ['xaxis', 'yaxis']);
    await drag([0.4, 0.4], [0.6, 0.55]); await dblclick();
    await expectSame('double-click', whole, ['xaxis', 'yaxis']);
  }],
  'coverage panel: home follows the exposure map that lands late': ['?view=coverage&delay=1200', async () => {
    // drawn first about the field center, then about the map's tangent point
    if ((await page.evaluate(() => document.querySelector('.js-plotly-plot')._fullData[0].type)) === 'heatmap') fail('the image was not held back');
    await drag([0.4, 0.4], [0.6, 0.55]);
    await page.waitForFunction(() => document.querySelector('.js-plotly-plot')._fullData[0]?.type === 'heatmap');
    await settle();
    const landed = await expectChanged('the map landed', home, ['xaxis', 'yaxis']);
    await drag([0.4, 0.4], [0.6, 0.55]); await dblclick();
    await expectSame('double-click', landed, ['xaxis', 'yaxis']);
    await drag([0.4, 0.4], [0.6, 0.55]);
    await page.locator('button', { hasText: /^Reset view$/ }).click(); await settle();
    await expectSame('Reset view', landed, ['xaxis', 'yaxis']);
  }],
  'cube viewer: loading and slicing keep the view': ['?view=ifu&cubeDelay=30', async () => {
    const traces = () => page.evaluate(() => document.querySelector('.js-plotly-plot')._fullData.map(t => t.name));
    const shapes = () => page.evaluate(() => (document.querySelector('.js-plotly-plot')._fullLayout.shapes ?? []).filter((sh) => !String(sh.xref).endsWith('domain')).length); // not the panel frames
    const plotWidth = () => page.evaluate(() => document.querySelector('.js-plotly-plot')._fullLayout.xaxis._length);
    const nav = page.locator('[aria-label="Channel"]');
    const channel = () => nav.getAttribute('aria-valuenow');
    await page.waitForSelector('canvas');
    await boxZoom();
    const zoomed = await ranges();
    const width = await plotWidth();
    await page.locator('button', { hasText: /^Load cube/ }).click();
    await page.waitForSelector('text=MB', { timeout: 3000 });            // the progress bar
    await page.waitForSelector('[aria-label="Channel"][tabindex="0"]', { timeout: 15000 });
    await settle();
    await expectSame('cube loaded', zoomed, XY);
    // the navigator spans the zoomed 1-D panel: a click in its middle picks a channel in view
    const n = await nav.boundingBox();
    await page.mouse.click(n.x + n.width / 2, n.y + n.height / 2); await settle();
    if ((await shapes()) < 1) fail('no channel cursor on the plot');
    const wave = await page.evaluate((c) => document.querySelector('.js-plotly-plot')._fullData.find(t => t.name === 'Flux').x[c], Number(await channel()));
    if (!(wave > zoomed.xaxis[0] && wave < zoomed.xaxis[1])) fail(`the navigator picked ${wave} µm, outside the view [${zoomed.xaxis}]`);
    await nav.focus();
    await page.keyboard.press('ArrowRight'); await page.keyboard.press('Shift+ArrowRight'); await settle();
    await expectSame('stepping channels', zoomed, XY);
    const box = await page.locator('[aria-label="IFU cube"] svg[preserveAspectRatio]').boundingBox();
    await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.5); await settle();
    if (!(await traces()).some(n => n.startsWith('spaxel'))) fail('no spectrum under the pointer');
    await tool('Spaxel: click to pin');
    if ((await page.evaluate(() => document.querySelector('.js-plotly-plot')._fullLayout.dragmode)) !== false) fail('a cube tool left the plot a drag');
    await page.mouse.click(box.x + box.width * 0.6, box.y + box.height * 0.4); await settle();
    await page.mouse.move(box.x + box.width * 0.3, box.y + box.height * 0.6); await settle();
    if ((await traces()).filter(n => n.startsWith('spaxel')).length !== 2) fail('a pinned spaxel and the hovered one are not two spectra');
    await expectSame('pin', zoomed, XY);
    await page.locator('[aria-label="IFU cube"]').focus(); await page.keyboard.press('Escape'); await settle();
    if ((await page.evaluate(() => document.querySelector('.js-plotly-plot')._fullLayout.dragmode)) !== 'zoom') fail('Escape did not return to zoom');
    if ((await plotWidth()) !== width) fail('the legend moved the plot');
    // a band by dragging, minus its continuum: the band and two side bands, on both panels
    await page.mouse.move(n.x + n.width * 0.4, n.y + n.height / 2); await page.mouse.down();
    await page.mouse.move(n.x + n.width * 0.45, n.y + n.height / 2, { steps: 4 }); await page.mouse.up(); await settle();
    await page.locator('button[title^="Subtract the continuum"]').click(); await settle();
    if ((await shapes()) < 6) fail('band minus continuum did not shade the band and its side bands');
    const before = await channel();
    await dblclick(); await expectSame('double-click', home, XY);
    await page.waitForTimeout(400);
    if ((await channel()) !== before) fail('the double-click moved the channel');
    const b = await page.locator('.nsewdrag.drag[data-subplot="xy"]').first().boundingBox();
    await page.mouse.click(b.x + b.width * 0.2, b.y + b.height * 0.5); await page.waitForTimeout(500);
    if ((await channel()) === before) fail('a click on the spectrum did not move the channel');
    await page.locator('button[title="White light (Esc)"]').click(); await settle();
    if ((await shapes()) !== 0) fail('white light left a band on the plot');
  }],
  'cube viewer: a drawn slit replaces the 2-D panel': ['?view=ifu', async () => {
    const y2 = () => page.evaluate(() => document.querySelector('.js-plotly-plot')._fullLayout.yaxis2.title.text);
    await page.locator('button', { hasText: /^Load cube/ }).click();
    await page.waitForSelector('[aria-label="Channel"][tabindex="0"]', { timeout: 15000 });
    await drag([0.25, 0.2], [0.5, 0.8], 'xy2');
    const zoomed = await ranges();
    await page.locator('button[title="Slit: drag along it"]').click();
    const box = await page.locator('[aria-label="IFU cube"] svg[preserveAspectRatio]').boundingBox();
    await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.5); await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.9, box.y + box.height * 0.5, { steps: 5 }); await page.mouse.up();
    await settle();
    if (!/PA/.test(await y2())) fail(`2-D panel is still the deployed one (${await y2()})`);
    await expectSame('slit drawn', zoomed, ['xaxis', 'xaxis3', 'yaxis']);
    await page.locator('button[title="Clear"]').click(); await settle();
    if (/PA/.test(await y2())) fail('Clear left the drawn slit in the 2-D panel');
  }],
  'cube viewer: the aperture correction scales a drawn circle': ['?view=ifu', async () => {
    const circle = () => page.evaluate(() => {
      const t = document.querySelector('.js-plotly-plot')._fullData.find(d => d.name.startsWith('aperture'));
      return { name: t.name, y: Array.from(t.y).filter(Number.isFinite).reduce((a, b) => a + b, 0) };
    });
    const button = page.locator('button[title="Point-source aperture correction"]');
    await page.locator('button', { hasText: /^Load cube/ }).click();
    await page.waitForSelector('[aria-label="Channel"][tabindex="0"]', { timeout: 15000 });
    await boxZoom();
    const zoomed = await ranges();
    await page.locator('button[title^="Aperture"]').click();
    const box = await page.locator('[aria-label="IFU cube"] svg[preserveAspectRatio]').boundingBox();
    const draw = async (spaxels) => {                            // 25 spaxels across
      const [x, y] = [box.x + box.width * 0.5, box.y + box.height * 0.5];
      await page.mouse.move(x, y); await page.mouse.down();
      await page.mouse.move(x + (box.width / 25) * spaxels, y, { steps: 5 }); await page.mouse.up(); await settle();
    };
    await draw(2.5);
    const plain = await circle();
    if (/corrected/.test(plain.name)) fail('corrected although the published spectrum is not');
    await button.click(); await settle();
    const on = await circle();
    if (!/corrected/.test(on.name)) fail(`the legend does not say so (${on.name})`);
    if (!(on.y / plain.y > 1.1 && on.y / plain.y < 1.3)) fail(`r = 0.25″ scaled by ${on.y / plain.y}`);
    await expectSame('correction on', zoomed, XY);
    await draw(7);                                               // past the curves
    if (!(await button.isDisabled()) || /corrected/.test((await circle()).name)) fail('r = 0.7″ was corrected');
    await draw(2.5);
    if (!/corrected/.test((await circle()).name)) fail('the choice was lost on the next circle');
  }],
  'comparison plot': ['?view=multi', async () => {
    const MX = ['xaxis', 'xaxis2'];
    await boxZoom();
    const zoomed = await expectChanged('box zoom', home, [...MX, 'yaxis']);
    await page.click('#toggle-source'); await settle(); await expectSame('hide a source', zoomed, [...MX, 'yaxis']);
    await toggle('Emission lines'); await expectSame('emission lines off', zoomed, [...MX, 'yaxis']);
    await bin(8); await expectSame('8 px', zoomed, [...MX, 'yaxis']); await bin('Off');
    await unit('fλ');
    const flam = await expectSame('fλ keeps x', zoomed, MX);
    await boxZoom(); await dblclick();
    const reset = await expectSame('double-click', home, MX);
    if (!same(reset.yaxis, flam.yaxis)) fail(`double-click in fλ: y is [${reset.yaxis}]`);
  }],
};

let home;
for (const [name, [query, run]] of Object.entries(scenarios)) {
  if (filter && !name.includes(filter)) continue;
  page = await browser.newPage({ viewport: { width: 1300, height: 1000 } });
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  page.on('console', m => { if (m.type() === 'error' && !m.text().includes('404')) errors.push(m.text().split('\n')[0]); });
  console.log(name);
  const before = failures;
  try {
    await page.goto(base + query);
    await page.waitForSelector('.js-plotly-plot .nsewdrag');
    await page.waitForTimeout(400);
    home = await ranges();
    await run();
  } catch (e) {
    fail(String(e).split('\n').slice(0, process.env.PW_DEBUG ? 12 : 1).join('\n'));
  }
  for (const e of errors) fail(`page error: ${e}`);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/${name.replace(/\W+/g, '-')}.png` });
  if (failures === before) console.log('    ✓');
  await page.close();
}

await browser.close();
await server.close();
console.log(failures ? `\n${failures} failure(s)` : '\nall passed');
process.exit(failures ? 1 : 0);
