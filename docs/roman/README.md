# Roman WFI arm: validation on simulated data

A record of the tests behind `cfpipe romanwfi`, with the figures the pull
request shows. Temporary, like everything under `docs/`: how the arm works is
in the module docstrings of `pipeline/campfire_pipeline/roman/` and
`imaging/exposure.py`, and what it must keep doing is in
`pipeline/tests/test_roman.py`.

## Data

Simulated High Latitude Wide Area Survey exposures from the Science Operations
Center (`s3://stpubdata/roman/nexus/soc_simulations/r00342/l2/`), visit
`r0034201001001001001`: F087, three exposures of 294 s, eighteen detectors
each, calibrated by `romancal` 0.23 (tweakreg complete). A field with one
5240 x 5240 tile at 55 mas (4.8 arcmin) selects four of the 54 detector
files; the dithers are about one detector wide, so most of the tile is covered
once.

The simulations carry no correlated read noise. The readout pattern used
below is measured: the difference of two 174 s thermal-vacuum darks of one
detector, divided by sqrt(2), median removed, in DN/s. It is the raw pattern,
with no reference-pixel correction, added unscaled to the 294 s exposures.
Both choices make it larger than what a real Level 2 file should carry, so
the test is on the hard side; it says nothing about how much banding the
operational reference-pixel correction leaves.

| pattern, in units of the white-noise expectation | |
|---|---|
| row medians (4088 pixels) | 11.8 |
| column medians | 4.6 |
| row medians per amplifier (124 or 128 pixels) | 2.4 |
| the same, with the row's common mode removed | 1.2 |
| correlation of one amplifier's row profile with another's | 0.8 |

Most of the banding is common to the 32 amplifiers of a row, which is why the
row term is one level per detector row.

## 1/f removal on one detector, against truth

`bkg` on one simulated detector with and without the pattern; what is left is
the pattern minus the difference of the two corrections.

![truth test](destripe_truth.png)

| rms, 10^-3 MJy/sr | added | left, default | left, `per_amp` | left, row and column terms off | white noise |
|---|---|---|---|---|---|
| row medians | 3.89 | 0.38 | 0.38 | 3.72 | 0.33 |
| column medians | 1.52 | 0.38 | 0.39 | 1.00 | 0.33 |
| amplifier levels | 1.16 | 0.05 | 0.04 | 0.07 | |
| 40 x 40 pixel means (4.4 arcsec) | 2.72 | 0.61 | 0.51 | 2.54 | 0.42 |

`per_amp` (each amplifier's slow drift, smoothed over 65 rows) brings the
4.4-arcsec scatter closer to the floor, but it lowers the same number on the
clean frame too (0.56 to 0.51): it takes real sky structure with it. It is
off by default. Two iterations give the same residuals as three, in 51 s
instead of 90 s per detector, most of it in the shared source-mask builder.

## Mosaics

The four detectors through the whole pipeline three times: the simulation as
it is, with the pattern added to every exposure (rolled and flipped
differently per exposure) and the row and column terms off, and with the
pattern and the default `bkg`.

![mosaics](mosaic_injected.png)

Robust scatter on blank sky of each mosaic minus the clean one, and of the
clean mosaic itself for scale (dashed in the figure):

| 10^-3 MJy/sr | pixel (55 mas) | 0.44 arcsec means | 4.4 arcsec means |
|---|---|---|---|
| pattern, row and column terms off, minus clean | 8.20 | 2.97 | 1.36 |
| pattern, default `bkg`, minus clean | 7.95 | 2.39 | 0.45 |
| clean mosaic | 8.70 | 2.47 | 0.34 |

The pattern carries the darks' white read noise as well as the banding, so
the pixel-scale difference is as large as the simulation's own noise either
way. The banding shows from about half an arcsecond up: at 4.4 arcsec the
default leaves a third of what the mosaic has without the two terms, and the
difference then averages down like the clean mosaic's own noise.

## Variances and the outlier pass

A Level 2 file gives the read-noise variance and a Poisson variance that is
the fitted rate times a constant, so it follows the pixel's own noise (their
correlation on blank sky is 0.85). The combine weights by `VAR_RNOISE` and
the outlier test takes it as the background noise. Left as the Level 2 read
noise (a tenth of the total), the outlier pass flagged 0.5 to 1.9% of the
pixels, 95% of them blank sky. `bkg` now writes the background-limited
variance there: read noise plus the measured Poisson coefficient times the
smooth background model, scaled to the sky scatter (a factor 1.20 to 1.24 on
these files). The pass then flags 0.001 to 0.003% of the pixels, nearly all
on sources.

Open: 1 to 4% of the pixels above S/N 50 are flagged. With one or two
exposures per sky position and a PSF narrower than a pixel, a star's core
differs between exposures by more than its noise; `[romanwfi.outlier]` `scale`
is the knob, to be set on data with real dither patterns.

## Alignment

The Level 2 WCS is already tied to Gaia, so `align` is off by default. To
test it, each exposure's WCS was rotated on the sky as one body (a shift of
0.3 to 0.4 arcsec and a roll of 18 to 81 arcsec about one point per
exposure), and the field aligned to a catalog of 4026 compact sources
measured on the unmoved exposures.

![alignment](align_recovery.png)

| detector | injected, rms mas | after align | after align, minus the null test |
|---|---|---|---|
| exposure 1, wfi12 | 298 | 7.3 | 1.7 |
| exposure 2, wfi11 | 476 | 1.8 | 1.0 |
| exposure 3, wfi10 | 460 | 3.1 | 0.3 |
| exposure 3, wfi13 | 583 | 2.7 | 0.4 |

The null test aligns the unmoved exposures to the same catalog. It moves
them by 2 to 6 mas, all four in the same direction: the catalog's positions
are `sep` barycenters, align measures its own centroids, and the two differ
by a few hundredths of a pixel on an undersampled PSF. That is a property of
this test's catalog, not of the alignment, and it is taken out in the last
column. Why wfi12's offset is the largest (6 mas) was not tracked down.

With NIRCam's `pool = "visit"` (exposures of a visit tied to each other by
shifts, then fitted as one body) exposure 1 was left 12.7 mas off: the
exposures had been given different rolls. `[romanwfi.align]` sets
`pool = "exposure"`.

Not tested: a field with several visits (the visit tie had nothing to tie
here), and borrowing another filter's solution, which is not supported
(`nircam/align/borrow.py` keys visits by JWST names).

## Cost

On a 4-core, 15 GB machine: `ingest` 3 to 5 s per detector; `bkg` about 55 s
and 3.6 GB per detector (double-precision copies of a 4088 x 4088 frame in
the shared chain), so `-p 3` at most there; the combine of four detectors
into the 5240 x 5240 tile about 8 minutes, 5 of them the outlier pass.

A worker killed for memory leaves `multiprocessing.Pool` waiting forever;
that is how the shared dispatcher behaves for every instrument.

## Not done

- Real Level 2 data: flags, saturation and persistence as they come, the
  residual banding after the reference-pixel correction, the gain and
  read-noise maps.
- Level 1 as a starting point.
- The web side, and publishing (`campfire deploy` does not read
  `[<field>.romanwfi]`).
