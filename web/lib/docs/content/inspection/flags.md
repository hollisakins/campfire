# Do Not Use

## The "do not use" mark

An inspector marks a spectrum **do not use** when it should not be used for measurements, for example because light from another source contaminates it or another spectrum overlaps it on the detector.

The mark belongs to one spectrum, not to the object, and it is separate from the [redshift quality](/docs/inspection/redshift-quality): an object can have a secure redshift while the fluxes of one of its spectra cannot be trusted. It carries an optional note, the name of the inspector and the date.

In the catalog it is the column `do_not_use`. To leave marked spectra out of a sample, use `do_not_use=False` in the [Python client](/docs/api/python-client#queryspectra).

<!-- live -->

In the portal, filter on **Do not use: no**; in the [REST API](/docs/api/rest#get-spectralist), use `do_not_use=false`.

### For inspectors

Click the ⊘ button in a spectrum's header, or in the list of spectra in inspection mode, and add a note if the reason is not obvious. Click it again to change the note or remove the mark.

When a marked spectrum is reprocessed and its data change, its object is marked as needing review, whatever its redshift quality. Look at the new spectrum, then remove the mark or keep it. To go through all such objects, filter on **Needs review** and start inspection mode.

<!-- /live -->

## What the reduction records

These come from the reduction, not from an inspector.

<!-- live -->

They are under the ⓘ button in a spectrum's header, and the portal can filter on them.

<!-- /live -->

| Quantity | Meaning |
|---|---|
| **Wavelength** | First and last wavelength with valid data |
| **Detector gap** | Wavelengths lost between the two detectors, when the gap falls inside the spectrum |
| **Extraction** | `optimal`, or `boxcar-3px` when the optimal extraction fell back to a 3-pixel boxcar; `aperture` for an IFU spectrum |
| **Background** | For each exposure, the numbers of the exposures subtracted from it as background. *Override* means they were chosen by hand, and *excluded* that the exposure is not in the combined spectrum |
| **Stuck shutters** | For each exposure, the shutters of the slitlet that were [stuck closed](/docs/reduction/nirspec#stuck-closed-shutters), numbered from 1 |

Stuck-closed shutters are also drawn on the map and the image cutouts, as dashed red outlines.

<!-- live -->

## Object classifications

The physical nature of an object (for example a little red dot or a broad-line source) is recorded with tags, which group objects into named lists that can be browsed and filtered on in the portal. The classes below are the ones inspectors use.

### Little Red Dot

Compact, red sources that are candidate high-redshift AGN. Characteristics:

- Very red in rest-frame optical (steep red continuum)
- Compact/unresolved in imaging
- May show broad emission lines
- Typically at z > 4

### Broad Line

Objects showing broad emission lines indicative of AGN activity:

- FWHM > 1000 km/s
- Common in Hα, Hβ, MgII, CIV
- Indicates Type 1 AGN / quasar
- May be combined with "Little Red Dot" if both apply

### Lyα Emitter (LAE)

Galaxies identified primarily by Lyman-alpha emission:

- Strong Lyα emission line
- Often asymmetric line profile
- Usually at z > 2
- May show Lyman break

### Balmer Break Galaxy (BBG)

Galaxies with prominent Balmer break:

- Clear 4000 Å / Balmer break
- Indicates intermediate-age stellar population
- Often at z ~ 1-3
- May show Balmer absorption lines

### [OIII] Emitter

Galaxies with strong [OIII] emission:

- Prominent [OIII] 4959, 5007 Å doublet
- High equivalent width
- Common at z ~ 1-3
- Often indicates high ionization / low metallicity

### Hα Emitter

Galaxies with strong Hα emission:

- Prominent Hα 6563 Å emission
- Star-forming indicator
- May show [NII] companions
- Common at z ~ 0.5-2.5 in NIRSpec

### Quiescent

Galaxies with little or no ongoing star formation:

- Red continuum
- Absorption-dominated spectrum
- Strong 4000 Å break
- No or weak emission lines

### Dusty

Galaxies with significant dust content:

- Very red continuum
- May show silicate absorption
- Attenuated UV/optical emission
- Can obscure emission lines

### Star

Stellar contaminants in the sample:

- Point source in imaging
- Stellar absorption features
- No redshift (z = 0)
- Mark as "Impossible" for redshift quality

<!-- /live -->
