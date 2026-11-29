# KleeKaiTE 0.1.0rc1 brings ARM64 portability, memory budgets, and Kairyu engine bindings to EDTA v2.3.5

`KleeKaiTE` (`0.1.0rc1`) is Kairyu Bio's `Canidae` downstream flavor of [`oushujun/EDTA`](https://github.com/oushujun/EDTA) (`v2.3.5`, commit `1863b320bd4a219ed21249fa1e7a2ed9b0446487`, `GPL-3.0` license). It preserves EDTA's TE filtering thresholds and biological classification logic without change, while fixing macOS/ARM64 portability defects, bounding RAM and JVM heap pressure on `8-16 GiB` workstations, and dispatching core tools to installed Kairyu Bio ARM64 engines.

## Key additions and portability fixes over upstream EDTA v2.3.5

- **Kairyu CLI (`kleekaite` / `python3 -m kleekaite` / `bin/kleekaite`)**:
  - `--doctor [--json]`: Audits host OS and CPU architecture (`arm64` vs `x86_64`), physical and container cgroup RAM, free scratch disk, Perl version and required CPAN modules, optional Python packages, native Kairyu Bio engines (`pumimask`/`RepeatMasker`, `mudirepeat`/`RepeatModeler`, `tollertr`/`trf`, `whippetmap`/`minimap2`, `colliebam`/`samtools`, `sheltiebed`/`bedtools`, `spitzgff`/`gffread`, `rmblastn`), and external TE engines (`gt`, `LTR_retriever`, `LTR_FINDER_parallel`, `LTR_HARVEST_parallel`, `TIR-Learner`, `HelitronScanner`, `GenericRepeatFinder`, `TEsorter`, `AnnoSINE_v2`, `blastn`/`makeblastdb`/`blastx`, `cd-hit-est`, `mdust`), distinguishing `native_arm64`, `script_portable`, `x86_64_rosetta`, and `missing`.
  - `--memory-budget <auto|BYTES|512M|4G>` and `--scratch-dir`: Computes Kairyu `MemoryTier` caps (`8GiB`, `16GiB`, `32GiB`, `64GiB+`), bounds EDTA `--threads`, sets `TMPDIR`, forwards `--memory-budget` to Kairyu engines where supported, and sets `KLEEKAITE_JAVA_XMX` so parallel `HelitronScanner` JVM workers stay inside the host RAM budget instead of requesting `4 x 10 GiB = 40 GiB`.
  - **Kairyu native `PATH` shim generator**: Exposes installed Kairyu Bio ARM64 binaries under upstream tool names (`RepeatMasker`, `RepeatModeler`, `trf`, `minimap2`, `samtools`, `bedtools`, `gffread`, `rmblastn`) with automatic fallback to system tools, plus a portable `timeout` shim when the host lacks GNU `timeout`.
- **Targeted macOS/ARM64 fixes in EDTA Perl and Python scripts**:
  - Replaced GNU-only `grep -P` with portable POSIX `grep -E` in `EDTA_raw.pl` (lines 614-615) and `bin/cleanup_TE.pl` (line 52).
  - Added zero-dependency `bin/run_with_timeout.pl` (prefers native `timeout`/`gtimeout`, falls back to POSIX Perl `fork`/`setpgrp`/`alarm`/SIGKILL returning exit code `137`) and updated `bin/cleanup_nested.pl`, `bin/cleanup_nested_old.pl`, `bin/TE_purifier.pl`, `bin/filter_helitronscanner.pl`, and `bin/flanking_filter.pl`.
  - Clamped RepeatMasker `-pa` to at least `1` when `-t < 4` in `bin/cleanup_TE.pl`, `bin/TE_purifier.pl`, and `bin/make_panTElib.pl` (fixing `-pa 0` crashes on low-RAM runs).
  - Updated `bin/run_helitron_scanner.py` to honor `KLEEKAITE_JAVA_XMX` (defaulting to `-Xmx10g` when unset).
  - Removed the unreferenced, sourceless x86-64 Linux ELF binary `bin/fffx`.

## Quick start

```bash
# Audit host RAM, Perl/Python runtimes, Kairyu engines, and external TE detectors
python3 -m kleekaite --doctor --memory-budget auto

# Print a resource-bounded EDTA plan without executing
python3 -m kleekaite --plan --genome test/genome.fa --memory-budget 4G --anno 1

# Run with an installed Kairyu Bio binary directory
python3 -m kleekaite --genome test/genome.fa --kairyu-bin-dir /path/to/kairyu/bin --memory-budget 8G
```

Upstream EDTA documentation is preserved in [UPSTREAM_EDTA_README.md](docs/UPSTREAM_EDTA_README.md).

## License

`KleeKaiTE` preserves upstream EDTA's `GPL-3.0` license verbatim in [LICENSE](LICENSE). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for component notices and external TE engine licenses.
