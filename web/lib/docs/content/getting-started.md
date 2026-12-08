# Getting Started

This page describes what can be done with and without an account, how to get access to proprietary data, and where things are in the portal.

## Without an account

The public data releases can be read without an account. Each release has a page under [Releases](/releases) with a description of the data, its documentation, its citation, and its downloads. The release's tables and data files can be downloaded from that page, and a spectroscopic release can be browsed in the portal. See [Data Releases](/docs/releases) for how to download and cite one.

## Creating an account

Anyone can create an account. Go to [/signup](/signup), enter your name, email and a password, then follow the confirmation link sent to your email. With an account you can browse the live archive of public programs, comment on objects, and organize objects with tags.

New accounts cannot submit visual inspections (redshift quality and flags). To contribute inspections, open your Profile page and use **Request inspection access** under "Role & permissions". An administrator reviews the request.

If you were given the login of a group account, you can use it to browse, but a group account cannot inspect objects, comment, or create tags.

### Access to proprietary data

Every account has access to the public data. Proprietary data, from programs still in their exclusive access period, require access to that program. Access is usually given through an access code, or granted directly by an administrator.

To redeem an access code:

1. Open your Profile page.
2. Enter the access code in the redemption form.
3. Click "Redeem".
4. The programs it covers appear in your access list.

## Finding your way around

The navigation bar has four sections.

| Section | What is there |
|---|---|
| **Imaging** | The imaging fields. Each field page shows the mosaics in every filter, with previews and downloads. The imaging data releases are listed here as well. |
| **Spectroscopy** | The NIRSpec spectroscopic database. **Catalog** is the searchable table of objects, **Tags** lists the tags that group objects, and **Metadata** describes the programs and observations. The spectroscopic data releases are listed here as well. |
| **Map** | An interactive sky map of the imaging. |
| **Docs** | This documentation. |

### The catalog

The NIRSpec catalog lists one row per object. It can be filtered by field, program, grating, redshift, redshift quality, flags, emission-line and photometric measurements, and searched by name or by coordinates. A filtered selection can be exported as a table, and its spectra can be downloaded together.

### The object page

Selecting an object opens its page, which has a tab for each grating the object was observed with, showing the 1D and 2D spectra, and tabs for the redshift fit, the photometry and nearby objects. The redshift, its quality and any flags are shown at the top. Accounts with inspection access also see the inspection controls. The meaning of the redshift quality and the flags is described under [Visual Inspection](/docs/inspection).

## Next steps

- [Data Releases](/docs/releases): download and cite a release
- [Data Products](/docs/data-products): what the files and tables contain
- [Visual Inspection](/docs/inspection): redshift quality, spectral features and flags
- [Programmatic Access](/docs/api): Python, command line, REST and SQL
