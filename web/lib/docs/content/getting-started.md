# Getting Started

This quickstart guide will help you get set up with CAMPFIRE and start accessing data products.

## Creating an account
Anyone can create an account. Go to [/signup](/signup), enter your name, email and a password, then follow the confirmation link sent to your email. With an account you can download the [data releases](/docs/releases).

<!-- live -->

You can also browse the live archive of public data, tag/comment on objects in the spectroscopic database, and explore the imaging mosaics.

By default, new accounts cannot submit visual inspections (redshift quality and flags). To contribute inspections, open your [profile](/profile) page and **request inspection access**. If you were given the login of a group account, you can use it to browse, but a group account cannot inspect objects, comment, or create tags.

<!-- /live -->

### Access to proprietary data

To access proprietary data (i.e., from programs still under the exclusive access period), you'll need to be given explicit access. This is typically done by entering an "access code" provided to you, or being granted access directly by an administrator. You can enter an access code on your [profile](/profile) page. 

<!-- live -->

## Finding your way around

The navigation bar has four sections.

| Section | What is there |
|---|---|
| **Imaging** | The imaging fields. Each field page shows the mosaics in every filter, with previews and downloads. Imaging data releases are listed here as well. |
| **Spectroscopy** | The NIRSpec spectroscopic database. **Catalog** is the searchable table of objects, **Tags** describes the object tagging system, and **Metadata** provides an overview of the programs and observations. The spectroscopic data releases are listed here as well. |
| **Map** | An interactive map of the CAMPFIRE imaging fields. The stretch and color compositing of the images can be updated on-the-fly, and the NIRSpec objects and MSA shutters can be displayed as an overlay.     |
| **Docs** | This documentation. You are here! |

### The catalog

The NIRSpec catalog lists one row per object. It can be filtered by field, program, grating, redshift, redshift quality, flags, emission-line and photometric measurements, and searched by name or by coordinates. A filtered selection can be exported as a table, and its spectra can be downloaded together.

### The object page

Selecting an object opens its page, which shows the 1D and 2D spectra of each grating the object was observed with, followed by the redshift fit, the emission lines, the photometry and nearby objects. The redshift, its quality and any flags are shown at the top. Accounts with inspection access also see the inspection controls. The meaning of the redshift quality and the flags is described under [Visual Inspection](/docs/inspection).

<!-- /live -->

## Next steps

- [Data Releases](/docs/releases): download and cite a release
- [Data Products](/docs/data-products): what the files and tables contain
- [Visual Inspection](/docs/inspection): redshift quality and flags
- [Programmatic Access](/docs/api): Python, command line and REST
