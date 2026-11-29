# Third-Party Notices for KleeKaiTE 0.1.0rc1

`KleeKaiTE` is Kairyu Bio's ARM64/Apple Silicon and RAM-aware downstream flavor of `EDTA`.

## Upstream Work Included Under GPL-3.0

- **EDTA (Extensive de novo TE Annotator)** (`https://github.com/oushujun/EDTA`)
  - Pinned release: `v2.3.5` (commit `1863b320bd4a219ed21249fa1e7a2ed9b0446487`, `master`)
  - Lead author: Shujun Ou and EDTA contributors
  - License: `GNU General Public License v3.0` (`LICENSE`, preserved verbatim)

## Bundled Upstream Helper Scripts with Distinct Upstream Notices

- `bin/ProcessRepeats`: Derived from RepeatMasker `4.2.2` by EDTA authors to add `-pa N` parallelism, carrying the Institute for Systems Biology `Open Source License v2.1 (OSL-2.1)` header (`Copyright (C) Institute for Systems Biology 2002-2012`, Arian Smit and Robert Hubley). Installed externally into RepeatMasker only if the user runs `bin/install_ProcessRepeats.sh`; never linked into `kleekaite`.
- `bin/buildSummary.pl`: Derived from RepeatMasker's `buildSummary` (`Robert M. Hubley`, Institute for Systems Biology disclaimer header).
- `bin/run_helitron_scanner.py`: Original author Michelle Stitzer, modified by Shujun Ou, Tianyu Lu, and Kenji Gerhardt (`GPL-3.0`).

## Removed Upstream Binary Artifact

- `bin/fffx` (a `2.5 MB` statically linked `x86-64` Linux ELF binary built with Rust `needletail 0.5.1` and `clap 4.5.2`, present in upstream `oushujun/EDTA v2.3.5` with no source code and zero references anywhere in the pipeline) was removed from `KleeKaiTE`.

## External Subprocess Engines (Not Bundled)

`KleeKaiTE` dispatches external bioinformatics engines as separate subprocesses (preferring installed Kairyu Bio ARM64 engines with automatic fallback to upstream tools):

- `PumiMask` / `RepeatMasker` (`OSL-2.1`) and `MudiRepeat` / `RepeatModeler` (`OSL-2.1`)
- `TollerTR` / `TRF` (`AGPL-3.0`)
- `WhippetMap` / `minimap2` (`MIT`), `CollieBAM` / `samtools` (`MIT`), `SheltieBed` / `bedtools` (`MIT`), `SpitzGFF` / `gffread` (`MIT`)
- `RMBlast` / `NCBI BLAST+` (`Public Domain`)
- `GenomeTools` (`ISC`), `LTR_retriever` (`GPL-3.0`), `LTR_FINDER_parallel` (`MIT`), `TIR-Learner` (`GPL-3.0`), `HelitronScanner` (`GPL-3.0`), `GenericRepeatFinder` / `grfmite-rs` (`GPL-3.0`), `TEsorter` (`GPL-3.0`), `AnnoSINE_v2` (`GPL-3.0`), `CD-HIT` (`GPL-2.0`), `mdust` (`Artistic`/`DFCI`).
