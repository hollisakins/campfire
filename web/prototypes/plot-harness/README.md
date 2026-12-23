# Spectrum plot harness

Mounts the real `SpectrumPlot` and `MultiSpectrumViewer` against synthetic
spectra, with no database, auth or Next.js: Vite aliases swap the data hooks
and contexts for the stand-ins in `mocks/`. Use it to check Plotly behavior
(zoom, reset, toggles) in a real browser.

```bash
npm run plot-check              # headless Chrome; asserts the zoom behavior
npm run plot-check -- "flux"    # only scenarios whose name contains "flux"
SHOTS=/tmp/shots npm run plot-check   # also save a screenshot per scenario
npm run plot-harness            # dev server on http://localhost:5199 to poke at by hand
```

`plot-check` needs Chrome installed (`PW_CHANNEL=msedge` uses Edge;
`PW_EXECUTABLE=<path>` any Chromium, `/opt/pw-browsers/chromium` in a Claude Code
cloud session). It is not part of CI.

Page options: `?view=single` (default), `?view=inspect` (inspection mode:
model and emission lines on, `f` / `y` shortcuts), `?view=multi` (comparison
plot), `?view=ifu` (an IFU spectrum and its cube viewer, the cube served
from a synthetic FITS file; `?cubeDelay=<ms>` slows each 256 KB of it);
`?heatDelay=<ms>` delays the 2-D payload and `?fitDelay=<ms>` the
zfit / line-fit sidecars, like the real staged load.

A scenario in `check.mjs` drives the page with the mouse and compares axis
ranges read from Plotly's computed layout. Add one there when fixing a plot
interaction bug.
