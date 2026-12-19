# Design: NIRSpec IFU in the portal

Follow-up to PR #911 (IFU reduction). Temporary design doc: delete when the work lands.

## 1. Where things stand

- An IFU target's `_spec.fits` (`pipeline/.../nirspec/ifu/spectrum.py`): `SPEC1D` as for MSA, then the
  cube (`SCI`, `ERR`, `DQ`, `WMAP`, `BKG`, `SRCMASK`), `APERTURE`, `ERRRATIO`, `EXPOSURES`. Primary
  header: `EXP_TYPE = 'NRS_IFU'`, `SRCRA/SRCDEC`, aperture `CFAPA`, `CFAPB` (semi-axes, arcsec),
  `CFAPPA` (deg E of N).
- **Deploy failed on it before phase 1**: `generate.py:_spectrum_data_from_hdul` reads `PROF1D` (KeyError), and
  would treat a 3D `SCI` as 2D past that. A full `campfire deploy` of an IFU observation aborts.
- Nothing in `supabase/`, `model/`, `layout/` or `web/` knows about IFU. `spectra` has no mode column;
  the IFU target gets no `shutters` rows, so the RGB inset draws nothing for it.
- The browser never reads `_spec.fits`; it reads JSON sidecars (`_spec_1d.json`, `_spec.json`,
  `_zfit.json`, `_lines.json`) through signed Worker URLs, gated by RLS on `spectra`. The Worker
  supports Range requests. Admin pages already range-read FITS in the browser (`lib/fits/fetch.ts`)
  and have a WebGL2 image viewer with stretch and colormaps (`lib/fits/viewer.ts`, `stretch.ts`,
  `colormaps.ts`, `zscale.ts`).
- What works unchanged on an IFU spectrum: the 1D sidecar, thumbnails, zfit and line-fit sidecars,
  `MultiSpectrumViewer` (1D only), the python client's `SpectrumData`.

## 2. Data path

### 2.1 Mode and aperture in the database

- `spectra.mode` (`msa` | `fixed_slit` | `ifu`, default `msa`), from `EXP_TYPE` at deploy. The viewer
  branches on it. (Fixed slit is not distinguished today; set it where `EXPOSURES.fixed_slit` says so.)
- The extraction aperture is drawn like a shutter, so it goes in **`shutters`** rather than a new table:
  one row per IFU target with `aperture_name = 'IFU'`, `shutter_state = 'source'`, a new
  `shape` column (`rect` default | `ellipse`), `aperture_width_arcsec = 2b`,
  `aperture_height_arcsec = 2a`, `position_angle = CFAPPA`. That reuses `get_nearby_shutters`, the
  inset, the map's slit layer, the DS9 `.reg` export, the server cutout figure and `dr_shutters` for
  releases; each needs only an ellipse branch next to its rectangle. Written by the pipeline's
  `summary` into `<obs>_shutters.ecsv` (it writes none for IFU today).
- The cube footprint (the IFU field, ~3.1″ square at the cube's PA) as a second row,
  `aperture_name = 'IFU_FOV'`, `shutter_state = 'field'`, `rect`: drawn as an unfilled outline in the
  inset, on the map and in the figure.

### 2.2 The cube in the browser

Size, per array (float32; ERR is the same again):

| | MSA 2D spectrum (`SCI`, median) | IFU cube (`SCI`, GS-3073) |
|---|---|---|
| prism | 0.05 MB (31 × 426) | 10.6 MB (941 × 51 × 55) |
| G395M | 0.15 MB | |
| G395H | 0.4 MB (31 × 3131) | 40.5 MB (3610 × 51 × 55) |

A cube is 100–200× a 2D spectrum. Lossless deflate halves it (byte shuffle adds little): the no-data
spaxels compress, the noise does not.

Decisions:

- **No rescaled or quantized copy of the cube.** The browser sees the values in the file.
- **Default view: a pseudo-2D spectrum, precomputed at deploy**, in the existing `_spec.json` format
  (`snr_2d`, `profile`, `profile_fit`, `profile_pix`), so the existing 2D panel shows it as it shows
  an MSA spectrum. The pseudo-slit runs through the target **along the IFU slices** (the direction
  measured from the slice WCS of the frames, not assumed from the PA), as wide as the extraction
  aperture; position along it is the spatial axis, the aperture's weights give `profile_fit`.
  `_spec.json` also carries the white-light image, the source mask and the aperture, so a small image
  panel paints at once.
- **The cube on request.** A "Load cube" button range-reads `SCI` and `ERR` from the published
  `_spec.fits` itself (big-endian float32, as `lib/fits/fetch.ts` does for S2D cells), with a progress
  bar from the response stream. No derived copy. Transfer, uncompressed: ~21 MB (prism), ~81 MB
  (G395H), SCI then ERR. Access goes through the spectrum's RLS like the FITS download.
- **Later, if that is too slow:** store the cube tile-compressed (lossless FITS tile compression)
  in `_spec.fits`: half the disk and transfer, read transparently by astropy. Needs a browser
  decoder (check `@fitsgl/core`'s) and changes the #911 format.

## 3. The cube viewer

Replaces the 2D panel of `SpectrumPlot` when `mode = 'ifu'` (per-spectrum card and inspection mode).
Everything else on the page is unchanged.

```
┌──────────── image ────────────┐ ┌──────────────── spectrum ────────────────────┐
│ white | slice | band | band−cont│ │ published aperture spectrum (all 1D features)│
│ | S/N     stretch  cmap  range  │ │ + hovered spaxel, pinned spaxels, drawn       │
│                                 │ │   aperture (dashed: display-grade)           │
│  target aperture, footprint,    │ │ band = drag a range; cursor = current channel│
│  source mask, pins, pseudo-slit │ │ ◀ ▶ step, ▶ play, jump to line @ z           │
└─────────────────────────────────┘ └──────────────────────────────────────────────┘
┌──────────── pseudo-2D: λ (or velocity about a line) × position along a pseudo-slit ───────────┐
└───────────────────────────────────────────────────────────────────────────────────────────────┘
```

Mock-up from the real GS-3073 cube: `campfire-ifu-scratch/qa/gs3073/cube_viewer_mockup.png`.

### 3.1 Parity with the current card (every feature kept)

fν/fλ toggle; zoom/pan kept in `usePlotView`; ±1σ band; emission-line markers and the redshift slider
with rest-frame axis; Auto-y; zfit model + χ²(z) panel; line-fit model with staleness; colormap and
min/max controls (now for the image and the pseudo-2D); hover readouts; fullscreen; PNG export; FITS
download; DQ flags; inspection keys (`f`, `y`, plus the global ones). The profile panel's role (where
the extraction sits) is taken by the aperture on the image and the pseudo-slit's profile.

### 3.2 New, cube-specific

- **Image modes**: white light; one channel (the slice); a band (sum over a range dragged on the
  spectrum); band minus continuum (from two side bands of the same width, adjustable); S/N of the
  band. Stretch linear/sqrt/log/asinh and zscale, colormaps from `lib/fits/`.
- **Slicing**: a channel cursor on the spectrum, ←/→ to step, shift for ×10, a play button, a band
  width control, and **jump to line**: the line list at the current z sets the band to that line.
- **Spaxel spectra**: hover a spaxel to overlay its spectrum, in its own units (never scaled: a
  scaled spaxel reads as a flux it is not); click to pin (colored, up to ~5); a readout of RA/Dec, value, S/N.
- **Drawn apertures**: drag a circle on the image for a live sum, overlaid dashed and labelled as a
  display extraction (no missing-spaxel correction, no covariance), with a `.csv`/`.reg` export.
- **Pseudo-2D (position–wavelength)**: the default slit along the slices (§2.2); with the cube
  loaded, any slit drawn on the image, rendered as the existing S/N heatmap with its
  profile panel; x in λ, or in velocity about a chosen line. This is the PV diagram of radio/IFU
  practice, and the familiar 2D spectrum for MSA users.
- **Overlays**: target apertures (all targets of the cube), source-mask contour, footprint; NIRCam
  contours from the inset's cutout (phase 3).
- **Channel maps** (phase 3): a grid of band images stepping through a line in velocity.

Not proposed: 3D volume rendering (unreadable on noisy data; no standard tool relies on it); moment
maps or line fitting per spaxel (the user's analysis, not the portal's).

### 3.3 Rendering

- Image: 49×49 values to a canvas `ImageData`, scaled up with smoothing off; overlays as SVG on top
  (as `TileThumbnail` does). WebGL is not needed at this size.
- Spectrum and pseudo-2D: Plotly (`scatter`, `heatmap` are already in the custom bundle).
- Before the cube is loaded: the precomputed pseudo-2D in the existing 2D panel, and the white-light
  image with the aperture. Everything in §3.2 that needs voxels waits for "Load cube".
- Decoding and band sums in a Web Worker (a G395H band-minus-continuum over the full cube is
  ~10⁷ adds: milliseconds). Inspection mode does not prefetch cubes.
- The new components are lazy chunks; the first-load budget is unaffected.

### 3.4 RGB inset

Draws the IFU target's ellipse (member color, like a source shutter) and the cube footprint (faint)
from the `shutters` rows of §2.1; `.reg` export gets `ellipse` and `box`.

## 4. Phases (one PR each)

1. **Data**: `spectra.mode`, `shutters.shape` (+ `dr_shutters`), model and migration; pipeline
   `summary` writes IFU aperture and footprint rows; `generate.py` IFU branch (pseudo-2D along the
   slices, white-light image, aperture); deploy of GS-3073 to a local Supabase end to end; the
   existing card shows it; inset ellipse.
2. **Viewer**: image modes, slicing, spaxel hover/pin, drawn apertures, pseudo-2D, all parity items;
   release/snapshot parity; plot-harness views for the cube viewer.
3. **Extras**: channel maps, NIRCam contours, velocity axis polish.

Phase 2 as built (`web/ifu-cube-viewer`, stacked on phase 1):

- The panel sits beside `SpectrumPlot` (`components/spectra/cube/CubePanel.tsx`, a 28 KB lazy chunk)
  and hands it overlay traces, cursor/band shapes and a drawn pseudo-slit (`cube/overlay.ts`); the
  plot keeps every parity item, and its zoom (`usePlotView`) holds through all of it (plot-harness
  scenarios `cube viewer: …`).
- The cube is read by `lib/cube/fits.ts` with one Range request for SCI+ERR, from the delivery
  front when it answers, else through `/api/spectrum/fits` (live) or
  `/api/catalog/<kind>/<tag>/spectrum/fits` (release, snapshot), which stream the range. GS-3073
  read locally in 0.13 s (prism) / 0.22 s (G395H).
- `lib/cube/cube.ts` mirrors `pseudo_slit_weights` / `pseudo_slit_spectrum`: on GS-3073 the
  browser's pseudo-slit matches the file's `P2D_SCI` to 6e-8 (both gratings). Arithmetic stays on
  the main thread: a G395H band image takes ~13 ms, a pseudo-slit ~30 ms.
- Deferred from §3.2: the band dragged on the spectrum (a drag zooms; the band is the cursor ±N
  channels), the velocity axis of the pseudo-2D, and the other targets' apertures on the image
  (needs the cube's `shutters` rows).

## 5. Open

- Whether `DQ`/`BKG` are loaded with the cube (proposal: no; `BKG` maybe as a toggle).
- Data releases: whether cubes ship in a release (`docs/design-public-releases-and-snapshots.md` says
  not yet).
