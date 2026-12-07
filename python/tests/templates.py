"""Templates of the tests' own.

The shipped templates (``campfire/data/*.md``) are the owner's words and
change whenever they are edited. Tests of the machinery (which value fills
which placeholder, what is left out, what is sent) must not quote them, so
every test runs against these instead (``conftest._test_templates``). Only
``test_the_shipped_templates_...`` reads the shipped files.
"""
_SPEC_BODY = '''## Holds

spectra={{n_spectra}} objects={{n_objects}} programs={{n_programs}} observations={{n_observations}} gratings={{gratings}}

inspected={{n_inspected}} secure={{n_secure}} probable={{n_probable}} tentative={{n_tentative}} impossible={{n_impossible}}

### Changed

{{what_changed}}

## Reduction

software={{pipeline_versions}} {{jwst_versions}} {{crds_contexts}}

docs={{method_docs}}
'''
_FIELD_BODY = '''## Holds

instruments={{instruments}} field={{field}}

### NIRCam

nircam={{nircam_n_filters}} ({{nircam_filters}}) tiles={{nircam_n_tiles}} area={{nircam_area}}

{{nircam_table}}

### MIRI

miri={{miri_n_filters}} ({{miri_filters}}) tiles={{miri_n_tiles}} area={{miri_area}}

{{miri_table}}

### Changed

{{what_changed}}

## Reduction

nircam-software={{nircam_pipeline_version}} {{nircam_jwst_version}} {{nircam_crds_context}}

miri-software={{miri_pipeline_version}} {{miri_jwst_version}} {{miri_crds_context}}

docs={{method_docs}}
'''
_RECORD_TAIL = '''
## Get

archive=campfire-{{tag}}.tar.gz

## Cite

> {{citation}}

ids={{program_ids}}

## Links

- {{release_page_url}}
- {{files_api_url}}
'''
TEMPLATES = {
    'release_page_spectroscopy.md': '<!-- a test template -->\n' + _SPEC_BODY + '\nmetadata={{metadata_url}}\n',
    'release_page_imaging.md': '<!-- a test template -->\nname={{release_name}}\n\n' + _FIELD_BODY,
    'zenodo_description_spectroscopy.md': '<!-- a test template -->\nrecord=NIRSpec {{version}}\n\n' + _SPEC_BODY + _RECORD_TAIL,
    'zenodo_description_imaging.md': '<!-- a test template -->\nrecord={{field}} {{version}}\n\n' + _FIELD_BODY + _RECORD_TAIL,
}
