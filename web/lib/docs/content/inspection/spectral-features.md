# Spectral Features

Alongside the redshift quality, an inspector records which features of the spectrum support the redshift. This documents the evidence behind each redshift and allows a catalog to be selected on it, for example to keep only redshifts confirmed by multiple emission lines. The automated redshift fit uses these features implicitly; recording them in the inspection states that a person has checked them.

## The features

| Feature | Description |
|---------|-------------|
| **Continuum Shape** | The overall spectral shape constrains the redshift (e.g., 1.6µm bump) |
| **Lyman Break** | Sharp break at rest-frame 1216 Å |
| **Balmer Break** | Break at rest-frame 3646 Å |
| **Absorption Features** | Stellar absorption lines |
| **Single Emission Line** | One clearly detected emission line |
| **Multiple Emission Lines** | Two or more emission lines detected |

More than one feature can be recorded for an object.

### Note on Continuum Shape

The overall shape of the spectral continuum can constrain the redshift even without discrete features, e.g. a red continuum slope for a dust-obscured stellar population or the 1.6µm stellar bump in low-z galaxies. 

This feature is recorded when the continuum color or shape significantly influenced the redshift, even in combination with other features.

### Note on single emission lines

This feature is recorded when **exactly one** emission line is detected. Single-line identifications are inherently uncertain due to line confusion. Bright single emission lines are typically Hα, but not always. 

**Guidance for inspectors on identifying a single line:**
1. Check line profile - Lyα often asymmetric, Hα often has [NII] wings
2. Check for faint companion lines/doublets (e.g., [OIII]5007,4959 and Hβ, [NII] and [SII] around Hα)
3. Check photometric redshift information, if available

> **Important:** Single emission lines typically warrant a "Tentative" quality rating unless other evidence strongly supports the identification.

## For inspectors: identifying features

1. **Enable emission line overlay** - Use the "Show emission lines" toggle in the plot controls
2. **Adjust the redshift slider** - See if lines align at different redshifts
3. **Check multiple gratings** - High-res gratings can resolve doublets
4. **Examine the 2D spectrum** - Verify features are real, not artifacts
5. **Compare to templates** - The `REDSHIFT` tab shows template fits and chi-sq as a function of redshift
