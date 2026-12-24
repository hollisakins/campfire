# Redshift Quality

The redshift quality is the grade an inspector assigns to an object's redshift after visual inspection. It states how confident the inspector is that the redshift is correct, so that an analysis can select or weight the catalog accordingly. It is stored in the catalog as `redshift_quality`, an integer from 0 to 4.

## The Five Quality Levels

| Value | Quality | Color | Confidence | Meaning |
|-------|---------|-------|------------|---------|
| 0 | **Not Inspected** | Gray | N/A | No one has inspected the object; the redshift is the automated fit |
| 1 | **Impossible** | Red | 0% | No redshift can be determined from the available data |
| 2 | **Tentative** | Orange | ~50% | Uncertain but feasible |
| 3 | **Probable** | Yellow | ~80% | Likely correct, but some doubt remains |
| 4 | **Secure** | Green | >95% | Highly confident; multiple features agree |

## How each level is assigned

The criteria below are the guidance given to inspectors.

### Not Inspected (Gray)

This is the state of every object before visual inspection. It cannot be selected by an inspector, who always assigns one of the other four levels.

### Impossible (Red)

Use this when you **cannot determine any redshift** from the available data. Common reasons:

- **No spectral features** - Featureless continuum or pure noise
- **Severe contamination** - Another source dominates the extraction
- **Data quality issues** - Detector gaps, stuck shutters, or other problems affecting key wavelengths

> **Note:** "Impossible" means you can't measure a redshift, not that the automated fit is wrong. If you can identify features but they suggest a different redshift, override the value and mark as Tentative or higher.

### Tentative (Orange, ~50% confidence)

Use this when you have **some evidence** for the redshift but significant uncertainty remains, e.g. single emission line, very weak emission features, or an ambiguous spectral break. 

![Example of a tentative spectrum: only has G395M observations, with a single emission line identified as Hα, but spec-z matches photo-z.](/docs/quality-tentative.png)

### Probable (Yellow, ~80% confidence)

Use this when the redshift is **likely correct** but you have some remaining doubt:

- **Single line at high SNR with other supporting evidence** - e.g., broad line, continuum shape, robust photoz
- **Strong break with some confirmation** - Lyman break with weak emission
- **Multiple weak lines** - Several features align but individually marginal
- **Reasonable but not perfect fit** - Need to followup with a more careful interactive spectral fit

![Example of a probable spectrum: multiple low-SNR lines consistent with [OIII] and Hα, though inconsistent with photo-z.](/docs/quality-probable.png)

### Secure (Green, >95% confidence)

Use this when you are **highly confident** in the redshift:

- **Multiple emission lines** - Two or more clearly identified lines at consistent redshift
- **Strong break with confirmation** - Clear Lyman/Balmer break plus emission lines
- **Absorption features match** - Stellar absorption lines at consistent redshift

![Example of a secure spectrum: many high-SNR emission lines](/docs/quality-secure.png)

## Overriding the Automated Redshift

When an inspector identifies a different redshift from the automated fit, they enter it in the "Override" field and assign a quality to it. The value is stored as `redshift_inspected`, and the catalog's `redshift` column then gives it in place of the automated redshift. Inspectors are encouraged to add a comment explaining the override.

