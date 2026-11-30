"""Tests for KleeKaiTE CLI, memory budgets, Kairyu PATH shims, perl -c checks, and EDTA utilities."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from kleekaite import UPSTREAM_COMMIT, UPSTREAM_LICENSE, UPSTREAM_TAG, __version__
from kleekaite.cli import main as cli_main
from kleekaite.memory import (
    GIB,
    MIB,
    HostMemory,
    compute_edta_budget,
    detect_linux_memory_in,
    parse_memory_size,
)
from kleekaite.tools import generate_shim_dir, resolve_engines, run_doctor


def _make_exec(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def test_parse_memory_size_and_cgroup_detection(tmp_path: Path) -> None:
    assert parse_memory_size("512M") == 512 * MIB
    assert parse_memory_size("4G") == 4 * GIB
    assert parse_memory_size("16GiB") == 16 * GIB
    with pytest.raises(ValueError):
        parse_memory_size("1M")
    with pytest.raises(ValueError):
        parse_memory_size("bad")

    meminfo = tmp_path / "meminfo"
    meminfo.write_text(
        "MemTotal:       67108864 kB\nMemFree:         4194304 kB\nMemAvailable:   33554432 kB\n",
        encoding="utf-8",
    )
    self_cg = tmp_path / "self_cgroup"
    self_cg.write_text("0::/slice/job1\n4:memory:/docker/c1\n", encoding="utf-8")
    cg_root = tmp_path / "cgroup"
    (cg_root / "slice" / "job1").mkdir(parents=True)
    (cg_root / "memory" / "docker" / "c1").mkdir(parents=True)
    (cg_root / "slice" / "job1" / "memory.max").write_text(f"{4 * GIB}\n", encoding="utf-8")
    (cg_root / "slice" / "job1" / "memory.current").write_text(f"{1 * GIB}\n", encoding="utf-8")

    hm = detect_linux_memory_in(meminfo, self_cg, cg_root)
    assert hm is not None
    assert hm.total_bytes == 4 * GIB
    assert hm.available_bytes == 3 * GIB
    assert hm.cgroup_limit_bytes == 4 * GIB


def test_edta_memory_budget_clamping_and_jvm_heap(tmp_path: Path) -> None:
    host_64 = HostMemory(total_bytes=64 * GIB, available_bytes=48 * GIB, cgroup_limit_bytes=None)

    p512 = compute_edta_budget(host=host_64, cpus=16, memory_budget="512M", scratch_dir=str(tmp_path))
    assert p512.tier == "8GiB"
    assert p512.mem_mb == 512
    assert p512.threads <= 2
    assert p512.rm_threads >= 1
    assert p512.helitron_java_xmx == "-Xmx256m"

    p4g = compute_edta_budget(host=host_64, cpus=16, memory_budget="4G", scratch_dir=str(tmp_path))
    assert p4g.tier == "8GiB"
    assert p4g.mem_mb == 4096
    assert p4g.threads <= 4
    assert p4g.per_worker_mem_mb <= 1024
    assert p4g.helitron_java_xmx.startswith("-Xmx")

    # Requesting 16 threads under a 4G budget clamps downward safely
    p4g_req = compute_edta_budget(
        host=host_64, cpus=16, memory_budget="4G", requested_threads=16, scratch_dir=str(tmp_path)
    )
    assert p4g_req.threads <= 4

    # Requesting 1 thread stays at 1 and RepeatMasker -pa stays >= 1
    p1 = compute_edta_budget(
        host=host_64, cpus=16, memory_budget="4G", requested_threads=1, scratch_dir=str(tmp_path)
    )
    assert p1.threads == 1
    assert p1.rm_threads == 1


def test_kairyu_shim_dispatch_and_upstream_fallback(tmp_path: Path) -> None:
    k_dir = tmp_path / "kairyu_bin"
    u_dir = tmp_path / "upstream_bin"

    _make_exec(k_dir / "whippetmap", '#!/usr/bin/env bash\necho "WHIPPETMAP:$*"\n')
    _make_exec(k_dir / "tollertr", '#!/usr/bin/env bash\necho "TOLLERTR:$*"\n')
    _make_exec(k_dir / "sheltiebed", '#!/usr/bin/env bash\necho "SHELTIEBED:$SHELTIEBED_MEMORY_BUDGET:$*"\n')
    _make_exec(k_dir / "pumimask", '#!/usr/bin/env bash\necho "PUMIMASK:$KAIRYU_MEMORY_BUDGET:$*"\n')
    _make_exec(u_dir / "samtools", '#!/usr/bin/env bash\necho "UPSTREAM_SAMTOOLS:$*"\n')

    resolved = resolve_engines(kairyu_bin_dirs=[k_dir], env={"PATH": str(u_dir)})
    by_name = {e.upstream_name: e for e in resolved}
    assert by_name["minimap2"].source == "kairyu"
    assert by_name["trf"].source == "kairyu"
    assert by_name["bedtools"].source == "kairyu"
    assert by_name["RepeatMasker"].source == "kairyu"
    assert by_name["samtools"].source == "upstream"
    assert by_name["LTR_retriever"].source == "missing"

    shim_dir = tmp_path / "shims"
    generate_shim_dir(shim_dir, resolved, memory_budget_bytes=512 * MIB, repo_root=REPO_ROOT)

    assert subprocess.check_output([str(shim_dir / "minimap2"), "-ax", "sr"], text=True).strip() == (
        "WHIPPETMAP:--memory-budget 512M -ax sr"
    )
    assert subprocess.check_output([str(shim_dir / "trf"), "in.fa"], text=True).strip() == (
        "TOLLERTR:--memory-budget 512M in.fa"
    )
    assert subprocess.check_output([str(shim_dir / "bedtools"), "merge"], text=True).strip() == (
        "SHELTIEBED:512M:merge"
    )
    assert subprocess.check_output([str(shim_dir / "RepeatMasker"), "-v"], text=True).strip() == (
        "PUMIMASK:512M:-v"
    )


def test_cli_doctor_and_plan_dry_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = cli_main(["--doctor", "--json", "--memory-budget", "512M"])
    assert rc == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["package"] == "kleekaite"
    assert doc["version"] == __version__
    assert doc["upstream"]["tag"] == UPSTREAM_TAG
    assert doc["upstream"]["commit"] == UPSTREAM_COMMIT
    assert doc["upstream"]["license"] == UPSTREAM_LICENSE
    assert doc["perl"]["available"] is True
    assert doc["resources"]["mem_mb"] == 512
    assert doc["resources"]["threads"] <= 2

    rc_plan = cli_main(
        [
            "--plan",
            "--json",
            "--genome",
            str(REPO_ROOT / "test" / "genome.fa"),
            "--memory-budget",
            "4G",
            "--scratch-dir",
            str(tmp_path),
            "--anno",
            "1",
        ]
    )
    assert rc_plan == 0
    plan = json.loads(capsys.readouterr().out)
    assert "--genome" in plan["command"]
    assert "--threads" in plan["command"]
    assert plan["env_overrides"]["KAIRYU_MEMORY_BUDGET"] == "4G"
    assert plan["env_overrides"]["KLEEKAITE_JAVA_XMX"].startswith("-Xmx")


def test_portable_timeout_helper_success_and_sigkill() -> None:
    helper = REPO_ROOT / "bin" / "run_with_timeout.pl"
    assert helper.is_file()

    # Fast command completes cleanly
    ok = subprocess.run(
        ["perl", str(helper), "-s", "KILL", "5s", sys.executable, "-c", "print('hello')"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0
    assert ok.stdout.strip() == "hello"

    # Hanging command gets SIGKILL -> exit 137 (even with PATH stripped of native timeout!)
    env_no_timeout = {"PATH": "/usr/bin:/bin"}
    # Invoke Perl fallback directly when timeout is hidden by setting PATH to empty + calling perl by full path
    perl_path = subprocess.check_output(["which", "perl"], text=True).strip()
    killed = subprocess.run(
        [perl_path, str(helper), "-s", "KILL", "1s", sys.executable, "-c", "import time; time.sleep(30)"],
        env={"PATH": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert killed.returncode == 137


def test_perl_syntax_all_active_edta_scripts() -> None:
    # Upstream bin/gff_cmb.pl is an unreferenced legacy script with a pre-existing upstream syntax error.
    known_upstream_legacy_broken = {"gff_cmb.pl"}
    scripts = [
        REPO_ROOT / "EDTA.pl",
        REPO_ROOT / "EDTA_raw.pl",
        REPO_ROOT / "EDTA_processK.pl",
    ] + sorted(
        p for p in (REPO_ROOT / "bin").glob("*.pl") if p.name not in known_upstream_legacy_broken
    )
    assert len(scripts) >= 75
    failures = []
    for script in scripts:
        proc = subprocess.run(["perl", "-c", str(script)], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            failures.append(f"{script.name}: {proc.stderr.strip()}")
    assert not failures, "\n".join(failures)
    assert not (REPO_ROOT / "bin" / "fffx").exists(), "Unused x86-64 ELF bin/fffx must not be shipped"


def test_edta_utilities_execute_cleanly_on_fixture_data(tmp_path: Path) -> None:
    genome = REPO_ROOT / "test" / "genome.fa"
    assert genome.is_file()

    # 1. count_base.pl on EDTA test/genome.fa
    cb = subprocess.run(
        ["perl", str(REPO_ROOT / "bin" / "count_base.pl"), str(genome)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert cb.stdout.strip()

    # 2. seqid_codec.pl encode_fasta + decode_fasta round-trip with long >50-char sequence IDs
    long_fa = tmp_path / "long_ids.fa"
    long_id_1 = "scaffold_canidae_chr1_very_long_identifier_exceeding_fifty_characters_0001"
    long_id_2 = "scaffold_canidae_chr2_very_long_identifier_exceeding_fifty_characters_0002"
    long_fa.write_text(
        f">{long_id_1}\nACGTACGTACGTACGTACGTACGTACGTACGTACGTACGT\n"
        f">{long_id_2}\nTTTTGGGGCCCCAAAATTTTGGGGCCCCAAAATTTTGGGG\n",
        encoding="utf-8",
    )
    mapfile = tmp_path / "seqid.map"
    encoded = tmp_path / "encoded.fa"
    decoded = tmp_path / "decoded.fa"
    subprocess.run(
        ["perl", str(REPO_ROOT / "bin" / "seqid_codec.pl"), "encode_fasta", str(long_fa), str(mapfile), str(encoded)],
        check=True,
    )
    assert mapfile.is_file() and mapfile.stat().st_size > 0
    subprocess.run(
        ["perl", str(REPO_ROOT / "bin" / "seqid_codec.pl"), "decode_fasta", str(encoded), str(mapfile), str(decoded)],
        check=True,
    )
    dec_txt = decoded.read_text(encoding="utf-8")
    assert f">{long_id_1}\n" in dec_txt and f">{long_id_2}\n" in dec_txt

    # 3. cleanup_tandem.pl (-trf 0) on synthetic FASTA
    cand_fa = tmp_path / "cand.fa"
    cand_fa.write_text(
        ">TE_good#LTR/Gypsy\n" + ("ACGTCTAG" * 20) + "\n"
        ">TE_short#DNA/TIR\nACGTACGT\n",
        encoding="utf-8",
    )
    cln = subprocess.run(
        [
            "perl",
            str(REPO_ROOT / "bin" / "cleanup_tandem.pl"),
            "-cleanN",
            "1",
            "-minlen",
            "80",
            "-trf",
            "0",
            "-f",
            str(cand_fa),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert ">TE_good#LTR/Gypsy" in cln.stdout
    assert ">TE_short#DNA/TIR" not in cln.stdout

    # 4. RMout2bed.pl + combine_overlap.pl + count_mask.pl pipeline
    rm_out = tmp_path / "sample.out"
    rm_out.write_text(
        "   SW   perc perc perc  query     position in query           matching       repeat              position in repeat\n"
        "score   div. del. ins.  sequence  begin     end    (left)    repeat         class/family      begin  end    (left)   ID\n"
        "\n"
        " 1200    5.2  0.0  0.0  chr1        100     300    (9700) +  TE_001         LTR/Gypsy             1  201       (0)    1\n"
        "  900    8.1  0.0  0.0  chr1        250     450    (9550) +  TE_001         LTR/Gypsy             1  201       (0)    2\n"
        "  850    4.0  0.0  0.0  chr2        500     700    (9300) C  TE_002         DNA/DTA             (0)  201         1    3\n",
        encoding="utf-8",
    )
    bed_out = subprocess.check_output(
        ["perl", str(REPO_ROOT / "bin" / "RMout2bed.pl"), str(rm_out)], text=True
    )
    assert "chr1\t100\t300" in bed_out
    bed_file = tmp_path / "sample.bed"
    bed_file.write_text(bed_out, encoding="utf-8")
    merged_file = tmp_path / "merged.bed"
    subprocess.run(
        ["perl", str(REPO_ROOT / "bin" / "combine_overlap.pl"), str(bed_file), str(merged_file), "5"],
        check=True,
    )
    merged = merged_file.read_text(encoding="utf-8")
    assert "chr1\t100\t450" in merged
    masked_bp = subprocess.check_output(
        ["perl", str(REPO_ROOT / "bin" / "count_mask.pl")], input=merged, text=True
    ).strip()
    assert int(masked_bp) > 0


def test_kd_prefixed_sibling_resolution_and_invalid_memory_budget_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    kd_dir = tmp_path / "kd_only_bin"
    legacy_dir = tmp_path / "legacy_bin"
    for name in (
        "kd-repeatmasker",
        "kd-repeatmodeler",
        "kd-trf",
        "kd-minimap2",
        "kd-samtools",
        "kd-bedtools",
        "kd-gffread",
    ):
        _make_exec(kd_dir / name, "#!/usr/bin/env bash\necho ok\n")
    _make_exec(legacy_dir / "whippetmap", "#!/usr/bin/env bash\necho legacy\n")

    resolved = resolve_engines(env={"PATH": f"{kd_dir}{os.pathsep}{legacy_dir}"})
    by_name = {e.upstream_name: e for e in resolved}
    for up, kd_bin in (
        ("RepeatMasker", "kd-repeatmasker"),
        ("RepeatModeler", "kd-repeatmodeler"),
        ("trf", "kd-trf"),
        ("minimap2", "kd-minimap2"),
        ("samtools", "kd-samtools"),
        ("bedtools", "kd-bedtools"),
        ("gffread", "kd-gffread"),
    ):
        assert by_name[up].source == "kairyu"
        assert by_name[up].executable is not None
        assert Path(by_name[up].executable).name == kd_bin

    for bad_argv in (
        ["--memory-budget", "bogus_xyz", "--doctor"],
        ["--memory-budget", "bogus_xyz"],
    ):
        rc = cli_main(bad_argv)
        captured = capsys.readouterr()
        assert rc == 2
        assert "Traceback" not in captured.err
        assert "ERROR" in captured.err
