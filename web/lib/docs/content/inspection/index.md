# Visual Inspection

Every spectrum in CAMPFIRE is fit for a redshift automatically. The automated fit is a starting point: a person then inspects the object, confirms or corrects the redshift, grades how reliable it is, and records problems with the data. The results of that inspection are part of the catalog, and anyone using CAMPFIRE redshifts should know how to read them.

## What inspection records

An inspection records three things.

| Quantity | Meaning | Described in |
|---|---|---|
| **Redshift** | The automated redshift, or the value the inspector entered in its place. | below |
| **Redshift quality** | How reliable the redshift is, in five levels from not inspected to secure. | [Redshift Quality](/docs/inspection/redshift-quality) |
| **Do not use** | A mark on a spectrum that should not be used for measurements, such as a contaminated one. | [Do Not Use](/docs/inspection/flags) |

An object that has not been inspected has redshift quality "Not Inspected" and carries only the automated redshift. Not every object has been inspected, and the fraction that has is stated on each data release's page.

### Which redshift to use

The catalog gives three redshift columns. `redshift_auto` is the automated fit. `redshift_inspected` is the value an inspector set, when they did. `redshift` is the best available value: the inspected redshift when there is one, otherwise the automated one. It is empty when the quality is "Impossible", meaning no redshift could be determined.

For most purposes, use `redshift` together with `redshift_quality`, and select on the quality appropriate to the analysis. "Secure" and "Probable" redshifts are suitable for most work. "Tentative" redshifts rest on limited evidence, often a single emission line. An uninspected redshift has not been checked by anyone.

<!-- live -->

## For inspectors

Inspection requires an account with inspection access, which can be requested from the Profile page. The rest of this page describes the inspection workflow.

### The workflow

1. **Open an object.** Use the catalog to find objects that have not been inspected.
2. **Review all the data.** Check the 1D and 2D spectra in every grating, the redshift fit, and the photometry.
3. **Assess the redshift.** Decide whether the automated redshift is correct, and how confident you are in it.
4. **Mark spectra not to use.** Mark any spectrum that should not be used for measurements.
5. **Save the inspection.** It is recorded with your name and the time.
6. **Comment if needed.** Use the discussion section for notes or questions.

### The object page

The object page is a single column of sections, with the redshift and its quality at the top.

| Section | Purpose |
|-----|---------|
| **Spectrum Comparison** | The 1D spectra of the object in every grating, plotted together |
| **Spectra** | The 1D and 2D spectrum of each grating |
| **Redshift Fit Summary** | The automated redshift fit of each spectrum |
| **Emission Lines** | Line fluxes measured at the inspected redshift |
| **Photometry** | The photometry and SED, when the object is matched to a photometric catalog |
| **Discussion** | Comments on the object |
| **Nearby Objects** | Other objects within 1 arcminute |

Accounts with inspection access also have the inspection panel, which stays on screen beside these sections.

![An object page, with three spectra in the comparison plot](/docs/inspection-overview.png)

### The Inspect panel

**Redshift override.** If the automated redshift is wrong, enter the correct value. Leave the field empty to accept the automated fit.

**Redshift quality.** This is the most important field. Select your confidence in the redshift. See [Redshift Quality](/docs/inspection/redshift-quality).

### Good practice

- **Inspect systematically.** Work through objects in order, without selecting the interesting ones.
- **Use all the information.** Check every grating, the 2D spectrum and the photometry.
- **Be conservative with quality.** When in doubt, use the lower level.
- **Record your reasoning.** Add a comment for ambiguous cases.
- **Ask for a second opinion.** Use comments to bring an object to others' attention.

### Working with the plots

A spectrum's header holds its [do-not-use mark](/docs/inspection/flags) (⊘), file and reduction details (ⓘ) and download (⤓); click the rest of it to open or close the spectrum. The toolbar above the plot:

- **Line markers** draws emission lines at the redshift of the **z** box and slider
- **Fits** overlays the redshift fit and the line fit; a dot marks a line fit made before the redshift changed or the spectrum was re-reduced
- **Bin** averages the drawn 1D spectrum over 2 to 16 pixels, weighted by inverse variance; the 2D panel, the fits and the downloads are not binned
- **Zoom** (the default) and **Pan** set what a drag does; **Home**, or a double-click, resets the view
- The last button opens the plot full screen

Click the flux axis label to switch between fν and fλ, linear and log, and an automatic or full range. The color bar beside the 2D panel sets its S/N scale: drag its ends or middle, double-click to reset, click for exact values and the colormap.

### IFU spectra

An IFU spectrum's plot has its cube beside the 2D panel: the white-light image, the target's aperture and the 2D spectrum's pseudo-slit, in S/N on the 2D panel's scale and colormap. **Load cube** reads the full cube, after which:

- **The bar under the 2D panel** sets what the image shows: click for one channel, drag for a band, drag a band's edges to change it; its **×** (or **Esc**) returns to white light, and **− cont** under the image subtracts the continuum measured in the grey side bands
- **Click the spectrum** to move there; **←** / **→** step one channel (**Shift**: ten), and **Space** or **▶** plays
- **Hover a spaxel** to plot its spectrum
- **Zoom**, **Pan** and the mouse wheel work on the image too; **Home**, or a double-click, resets it
- Three toolbar tools work on the image: **Spaxel** pins up to five spaxels' spectra, **Aperture** sums a drawn circle into a spectrum (downloadable as CSV with its DS9 region; the target button applies the point-source aperture correction, for a radius of 0.10″ to 0.50″), and **Slit** lays a pseudo-slit at any angle, shown in the 2D panel in place of the published one; **Esc** returns to Zoom

Spectra summed in the viewer are for display: the published spectrum is the extraction.

<!-- /live -->
