"""KleeKaiTE CLI entrypoint (--doctor, --plan/--dry-run, run, --memory-budget, PATH shims)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from . import UPSTREAM_COMMIT, UPSTREAM_LICENSE, UPSTREAM_TAG, __version__
from .memory import GIB, compute_edta_budget, format_size_flag, parse_memory_size
from .tools import generate_shim_dir, resolve_engines, run_doctor


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _format_gib(num_bytes: int) -> str:
    return f"{num_bytes / GIB:.2f} GiB"


def _print_doctor_human(report: Dict[str, object]) -> None:
    host = report["host"]
    res = report["resources"]
    perl = report["perl"]
    k_eng = report["kairyu_engines"]
    ext_eng = report["external_te_engines"]
    warnings = report["warnings"]

    print(
        f"KleeKaiTE {report['version']} (upstream EDTA {UPSTREAM_TAG} @ {UPSTREAM_COMMIT[:12]}, {UPSTREAM_LICENSE})"
    )
    print(
        f"Host: {host['system']} {host['machine']} | Python {host['python_version']} | "
        f"Perl {perl['version']} | CPUs: {host['logical_cpus']} | native timeout: {host['timeout_native']}"
    )
    hm = res["host"]
    print(
        f"Memory: total {_format_gib(hm['total_bytes'])}, available {_format_gib(hm['available_bytes'])}, "
        f"tier={res['tier']}, mode={res['budget_mode']}, budget={res['mem_mb']} MiB "
        f"(requested: {res['requested_memory_budget']})"
    )
    print(
        f"EDTA caps: threads={res['threads']}, rm_threads={res['rm_threads']}, "
        f"HelitronScanner JVM={res['helitron_java_xmx']} (per-worker {res['per_worker_mem_mb']} MiB)"
    )
    print(
        f"Scratch: {res['scratch']['path']} | free {_format_gib(res['scratch']['free_bytes'])}"
    )

    print("\nKairyu Bio native engines (preferred over upstream):")
    for e in k_eng:
        mb = " +mem-budget" if e["forwards_memory_budget"] else ""
        exe = e["executable"] or "-"
        print(
            f"  {e['upstream_name']:14s} <- {str(e['kairyu_name']):12s} : "
            f"{e['source']:8s} [{e['arm64_status']:15s}]{mb} ({exe})"
        )

    print("\nExternal TE detectors and helpers:")
    for e in ext_eng:
        exe = e["executable"] or "-"
        print(
            f"  {e['upstream_name']:20s} : {e['source']:8s} [{e['arm64_status']:15s}] ({exe})"
        )

    if warnings:
        print("\nWarnings:")
        for w in warnings:
            print(f"  - {w}")


def build_edta_command(
    genome: str,
    threads: int,
    edta_pl: Path,
    species: str = "others",
    step: str = "all",
    sensitive: int = 0,
    anno: int = 0,
    evaluate: int = 0,
    overwrite: int = 0,
    cds: Optional[str] = None,
    curatedlib: Optional[str] = None,
    exclude: Optional[str] = None,
    extra_args: Sequence[str] = (),
) -> List[str]:
    cmd: List[str] = [
        "perl",
        str(edta_pl),
        "--genome",
        genome,
        "--species",
        species,
        "--step",
        step,
        "--sensitive",
        str(sensitive),
        "--anno",
        str(anno),
        "--evaluate",
        str(evaluate),
        "--overwrite",
        str(overwrite),
        "--threads",
        str(threads),
    ]
    if cds:
        cmd.extend(["--cds", cds])
    if curatedlib:
        cmd.extend(["--curatedlib", curatedlib])
    if exclude:
        cmd.extend(["--exclude", exclude])
    cmd.extend(extra_args)
    return cmd


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kleekaite",
        description=(
            "KleeKaiTE: ARM64/Apple Silicon and RAM-aware Kairyu Bio wrapper for EDTA v2.3.5 (GPL-3.0)."
        ),
    )
    parser.add_argument("--version", action="version", version=f"kleekaite {__version__}")
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="Audit host OS/arch, RAM/cgroup limits, Perl/Python runtimes, Kairyu engines, and external TE engines.",
    )
    parser.add_argument(
        "--plan",
        "--dry-run",
        dest="plan_only",
        action="store_true",
        help="Print the resource-bounded EDTA command, env vars, and Kairyu PATH shims without running EDTA.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    parser.add_argument(
        "--memory-budget",
        default=os.environ.get("KAIRYU_MEMORY_BUDGET", "auto"),
        help="Memory budget cap ('auto', bytes, or human size like '512M', '4G', '16GiB').",
    )
    parser.add_argument(
        "--scratch-dir",
        default=None,
        help="Scratch directory exported as TMPDIR.",
    )
    parser.add_argument(
        "--scratch-budget",
        default="auto",
        help="Advisory scratch disk budget ('auto' or human size).",
    )
    parser.add_argument(
        "-t",
        "--threads",
        type=int,
        default=None,
        help="Requested worker threads (bounded downward by --memory-budget).",
    )
    parser.add_argument(
        "--kairyu-bin-dir",
        action="append",
        default=[],
        help="Directory containing installed Kairyu Bio binaries (repeatable).",
    )
    parser.add_argument("--genome", default=None, help="Input genome FASTA for EDTA.")
    parser.add_argument("--species", default="others", help="EDTA --species (Rice, Maize, others).")
    parser.add_argument("--step", default="all", help="EDTA --step (all, filter, final, anno).")
    parser.add_argument("--sensitive", type=int, default=0, choices=[0, 1], help="EDTA --sensitive [0|1].")
    parser.add_argument("--anno", type=int, default=0, choices=[0, 1], help="EDTA --anno [0|1].")
    parser.add_argument("--evaluate", type=int, default=0, choices=[0, 1], help="EDTA --evaluate [0|1].")
    parser.add_argument("--overwrite", type=int, default=0, choices=[0, 1], help="EDTA --overwrite [0|1].")
    parser.add_argument("--cds", default=None, help="Optional CDS FASTA for EDTA --cds.")
    parser.add_argument("--curatedlib", default=None, help="Optional curated TE library for EDTA --curatedlib.")
    parser.add_argument("--exclude", default=None, help="Optional BED file for EDTA --exclude.")
    parser.add_argument("--shim-dir", default=None, help="Optional persistent directory for generated Kairyu PATH shims.")
    parser.add_argument(
        "extra_edta_args",
        nargs=argparse.REMAINDER,
        help="Extra arguments forwarded to EDTA.pl after '--'.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    k_dirs = [Path(d) for d in (args.kairyu_bin_dir or [])]

    try:
        if args.doctor:
            report = run_doctor(
                memory_budget=args.memory_budget,
                scratch_budget=args.scratch_budget,
                scratch_dir=args.scratch_dir,
                requested_threads=args.threads,
                kairyu_bin_dirs=k_dirs,
                sanitize_paths=True,
            )
            if args.json:
                print(json.dumps(report, indent=2))
            else:
                _print_doctor_human(report)
            return 0

        if not args.genome:
            if args.memory_budget and str(args.memory_budget).strip().lower() != "auto":
                parse_memory_size(args.memory_budget)
            if args.scratch_budget and str(args.scratch_budget).strip().lower() != "auto":
                parse_memory_size(args.scratch_budget)
            parser.print_help()
            return 0

        plan = compute_edta_budget(
            memory_budget=args.memory_budget,
            scratch_dir=args.scratch_dir,
            scratch_budget=args.scratch_budget,
            requested_threads=args.threads,
        )
    except ValueError as exc:
        print(f"kd-edta: ERROR: {exc}", file=sys.stderr)
        return 2
    resolved = resolve_engines(kairyu_bin_dirs=k_dirs)
    extra = list(args.extra_edta_args or [])
    if extra and extra[0] == "--":
        extra = extra[1:]

    edta_pl = _repo_root() / "EDTA.pl"
    cmd = build_edta_command(
        genome=args.genome,
        threads=plan.threads,
        edta_pl=edta_pl,
        species=args.species,
        step=args.step,
        sensitive=args.sensitive,
        anno=args.anno,
        evaluate=args.evaluate,
        overwrite=args.overwrite,
        cds=args.cds,
        curatedlib=args.curatedlib,
        exclude=args.exclude,
        extra_args=extra,
    )

    env_overrides = {
        "KAIRYU_MEMORY_BUDGET": format_size_flag(plan.effective_memory_bytes),
        "KLEEKAITE_JAVA_XMX": plan.helitron_java_xmx,
        "TMPDIR": plan.scratch.path,
    }

    temp_ctx: Optional[tempfile.TemporaryDirectory[str]] = None
    if args.shim_dir:
        shim_dir = Path(args.shim_dir).resolve()
    else:
        temp_ctx = tempfile.TemporaryDirectory(prefix="kleekaite_shims_")
        shim_dir = Path(temp_ctx.name) / "shims"

    try:
        generate_shim_dir(
            shim_dir,
            resolved,
            memory_budget_bytes=plan.effective_memory_bytes,
            repo_root=_repo_root(),
        )

        if args.plan_only:
            payload = {
                "command": cmd,
                "shim_dir": str(shim_dir),
                "env_overrides": env_overrides,
                "resources": plan.to_dict(),
                "kairyu_shims": [e.upstream_name for e in resolved if e.source == "kairyu"],
            }
            if args.json:
                print(json.dumps(payload, indent=2))
            else:
                print(f"KleeKaiTE {__version__} dry-run plan:")
                print(f"  Memory budget: {plan.mem_mb} MiB ({plan.tier}, {plan.budget_mode})")
                print(f"  Threads:       {plan.threads} (RepeatMasker -pa {plan.rm_threads})")
                print(f"  Helitron JVM:  {plan.helitron_java_xmx}")
                print(f"  TMPDIR:        {plan.scratch.path}")
                print(f"  Kairyu shims:  {', '.join(payload['kairyu_shims']) or 'none'}")
                print(f"  Command:       {' '.join(cmd)}")
            return 0

        run_env = dict(os.environ)
        run_env.update(env_overrides)
        run_env["PATH"] = f"{shim_dir}{os.pathsep}{run_env.get('PATH', '')}"
        proc = subprocess.run(cmd, env=run_env, check=False)
        return proc.returncode
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
