# Golden imaging release

Three mosaics of the seed field, of two instruments, for tests. Not a data release.

## Getting the files

The data files are served by CAMPFIRE and require a CAMPFIRE account, which
can be created [here](https://campfire-jwst.org/signup). With an account, the data files can be
browsed and downloaded from the [release page](https://campfire-jwst.org/releases/a2744-v0.1), or
fetched with the CAMPFIRE Python client:

```
pip install campfire-jwst
campfire login
campfire pull im --dr a2744-v0.1 --all
```

`tables/files.ecsv` lists every data file with its size and sha256. The large
files of an old release may be retired; its tables, documentation and
checksums remain.
