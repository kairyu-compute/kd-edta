"""Kairyu native engine resolution, external TE engine audit, PATH shims, and --doctor."""

from __future__ import annotations

import importlib.util
import os
import platform
import shlex
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from . import (
    UPSTREAM_BRANCH,
    UPSTREAM_COMMIT,
    UPSTREAM_LICENSE,
    UPSTREAM_NAME,
    UPSTREAM_REPO,
    UPSTREAM_TAG,
    __version__,
)
from .memory import EdtaResourcePlan, compute_edta_budget, format_size_flag


@dataclass(frozen=True)
class EngineSpec:
    upstream_name: str
    kairyu_name: Optional[str]
    category: str  # "kairyu_core" or "external_te"
    role: str
    supports_memory_budget: bool = False
    memory_budget_env: Optional[str] = None
    alt_names: Tuple[str, ...] = ()
    legacy_kairyu_names: Tuple[str, ...] = ()


KAIRYU_ENGINE_SPECS: Tuple[EngineSpec, ...] = (
    EngineSpec(
        "RepeatMasker",
        "kd-repeatmasker",
        "kairyu_core",
        "Homology TE masking",
        legacy_kairyu_names=("pumimask",),
    ),
    EngineSpec(
        "RepeatModeler",
        "kd-repeatmodeler",
        "kairyu_core",
        "De novo repeat family discovery",
        legacy_kairyu_names=("mudirepeat",),
    ),
    EngineSpec(
        "trf",
        "kd-trf",
        "kairyu_core",
        "Tandem repeat finding",
        supports_memory_budget=True,
        legacy_kairyu_names=("tollertr",),
    ),
    EngineSpec(
        "minimap2",
        "kd-minimap2",
        "kairyu_core",
        "Sequence alignment",
        supports_memory_budget=True,
        legacy_kairyu_names=("whippetmap",),
    ),
    EngineSpec(
        "samtools",
        "kd-samtools",
        "kairyu_core",
        "BAM/FASTA indexing",
        legacy_kairyu_names=("colliebam",),
    ),
    EngineSpec(
        "bedtools",
        "kd-bedtools",
        "kairyu_core",
        "Genomic interval operations",
        memory_budget_env="SHELTIEBED_MEMORY_BUDGET",
        legacy_kairyu_names=("sheltiebed",),
    ),
    EngineSpec(
        "gffread",
        "kd-gffread",
        "kairyu_core",
        "GFF/GTF sequence extraction",
        legacy_kairyu_names=("spitzgff",),
    ),
    EngineSpec("rmblastn", "rmblastn", "kairyu_core", "RMBlast repeat search engine"),
)

EXTERNAL_TE_ENGINE_SPECS: Tuple[EngineSpec, ...] = (
    EngineSpec("gt", None, "external_te", "GenomeTools LTRharvest structural LTR detector"),
    EngineSpec("LTR_retriever", None, "external_te", "High-accuracy LTR retrotransposon filtering"),
    EngineSpec("LTR_FINDER_parallel", None, "external_te", "Parallel LTR_FINDER structural LTR detector"),
    EngineSpec("LTR_HARVEST_parallel", None, "external_te", "Parallel LTRharvest wrapper"),
    EngineSpec("TIR-Learner", None, "external_te", "Machine-learning TIR transposon classifier", alt_names=("TIR-Learner.py",)),
    EngineSpec("HelitronScanner", None, "external_te", "Helitron rolling-circle TE detector"),
    EngineSpec("GenericRepeatFinder", None, "external_te", "Terminal inverted repeat finder", alt_names=("grf-main", "grfmite-rs")),
    EngineSpec("TEsorter", None, "external_te", "REXdb protein-domain TE superfamily classifier"),
    EngineSpec("AnnoSINE_v2", None, "external_te", "Structural SINE detector"),
    EngineSpec("blastn", None, "external_te", "NCBI BLAST+ nucleotide search"),
    EngineSpec("makeblastdb", None, "external_te", "NCBI BLAST+ database builder"),
    EngineSpec("blastx", None, "external_te", "NCBI BLAST+ translated protein search"),
    EngineSpec("cd-hit-est", None, "external_te", "Nucleotide sequence clustering"),
    EngineSpec("mdust", None, "external_te", "Low-complexity sequence masking"),
)

REQUIRED_PERL_MODULES: Tuple[str, ...] = (
    "FindBin",
    "File::Basename",
    "File::Spec",
    "File::Temp",
    "Getopt::Long",
    "Pod::Usage",
    "Cwd",
    "POSIX",
    "threads",
    "Thread::Queue",
    "Digest::MD5",
    "Text::Soundex",
)

OPTIONAL_PYTHON_PACKAGES: Tuple[str, ...] = (
    "Bio",
    "numpy",
    "pandas",
    "pyfastx",
    "torch",
)


@dataclass(frozen=True)
class ResolvedEngine:
    upstream_name: str
    kairyu_name: Optional[str]
    category: str
    role: str
    source: str  # "kairyu", "upstream", "missing"
    executable: Optional[str]
    arch: Optional[str]
    arm64_status: str  # "native_arm64", "script_portable", "x86_64_rosetta", "x86_64_native", "missing", "unknown"
    supports_memory_budget: bool
    memory_budget_env: Optional[str]


def sanitize_display_path(path_str: Optional[str], home_dir: Optional[Path] = None) -> Optional[str]:
    if not path_str:
        return None
    home = str((home_dir or Path.home()).resolve())
    try:
        resolved = str(Path(path_str).resolve())
    except OSError:
        resolved = path_str
    for cand in (path_str, resolved):
        if cand == home:
            return "<HOME>"
        if cand.startswith(home + os.sep):
            return "<HOME>" + cand[len(home) :]
    return path_str


def detect_binary_arch(path_str: Optional[str]) -> Optional[str]:
    if not path_str:
        return None
    p = Path(path_str)
    if not p.is_file():
        return None
    try:
        head = p.read_bytes()[:4]
    except OSError:
        return None
    if head.startswith(b"#!"):
        return "script"
    try:
        out = subprocess.check_output(["file", "-b", str(p)], text=True, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    lower = out.lower()
    if "arm64" in lower or "aarch64" in lower:
        if "x86_64" in lower:
            return "universal(arm64+x86_64)"
        return "arm64"
    if "x86_64" in lower or "x86-64" in lower:
        return "x86_64"
    if "script" in lower or "text" in lower:
        return "script"
    return "unknown"


def classify_arm64_status(arch: Optional[str], host_machine: str) -> str:
    if arch is None:
        return "missing"
    if arch in ("arm64", "universal(arm64+x86_64)"):
        return "native_arm64"
    if arch == "script":
        return "script_portable"
    if arch == "x86_64":
        return "x86_64_rosetta" if host_machine.lower() in ("arm64", "aarch64") else "x86_64_native"
    return "unknown"


def _find_in_dirs(names: Sequence[str], search_dirs: Sequence[Path], env_path: str) -> Optional[str]:
    for name in names:
        for d in search_dirs:
            cand = d / name
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        found = shutil.which(name, path=env_path)
        if found:
            return found
    return None


def resolve_engines(
    kairyu_bin_dirs: Sequence[Path] = (),
    env: Optional[Mapping[str, str]] = None,
) -> List[ResolvedEngine]:
    env_map = dict(os.environ if env is None else env)
    env_path = env_map.get("PATH", "")
    host_machine = platform.machine()

    extra_dirs: List[Path] = list(kairyu_bin_dirs)
    env_kairyu_dir = env_map.get("KAIRYU_BIN_DIR", "").strip()
    if env_kairyu_dir:
        for entry in env_kairyu_dir.split(os.pathsep):
            if entry:
                extra_dirs.append(Path(entry))

    resolved: List[ResolvedEngine] = []
    for spec in KAIRYU_ENGINE_SPECS + EXTERNAL_TE_ENGINE_SPECS:
        if spec.kairyu_name and spec.kairyu_name != spec.upstream_name:
            k_candidates = (spec.kairyu_name,) + spec.legacy_kairyu_names
            k_exec = _find_in_dirs(k_candidates, extra_dirs, env_path)
            if k_exec:
                arch = detect_binary_arch(k_exec)
                resolved.append(
                    ResolvedEngine(
                        upstream_name=spec.upstream_name,
                        kairyu_name=spec.kairyu_name,
                        category=spec.category,
                        role=spec.role,
                        source="kairyu",
                        executable=k_exec,
                        arch=arch,
                        arm64_status=classify_arm64_status(arch, host_machine),
                        supports_memory_budget=spec.supports_memory_budget,
                        memory_budget_env=spec.memory_budget_env,
                    )
                )
                continue

        candidates = (spec.upstream_name,) + spec.alt_names
        u_exec = _find_in_dirs(candidates, extra_dirs, env_path)
        if u_exec:
            arch = detect_binary_arch(u_exec)
            is_kairyu_dir = bool(
                spec.kairyu_name == spec.upstream_name
                and any(str(d) in u_exec for d in extra_dirs)
            )
            resolved.append(
                ResolvedEngine(
                    upstream_name=spec.upstream_name,
                    kairyu_name=spec.kairyu_name,
                    category=spec.category,
                    role=spec.role,
                    source="kairyu" if is_kairyu_dir else "upstream",
                    executable=u_exec,
                    arch=arch,
                    arm64_status=classify_arm64_status(arch, host_machine),
                    supports_memory_budget=False,
                    memory_budget_env=None,
                )
            )
        else:
            resolved.append(
                ResolvedEngine(
                    upstream_name=spec.upstream_name,
                    kairyu_name=spec.kairyu_name,
                    category=spec.category,
                    role=spec.role,
                    source="missing",
                    executable=None,
                    arch=None,
                    arm64_status="missing",
                    supports_memory_budget=spec.supports_memory_budget,
                    memory_budget_env=spec.memory_budget_env,
                )
            )
    return resolved


def audit_perl_runtime(env: Optional[Mapping[str, str]] = None) -> Dict[str, object]:
    env_path = (env if env is not None else os.environ).get("PATH", "")
    perl_bin = shutil.which("perl", path=env_path)
    if not perl_bin:
        return {"available": False, "version": None, "modules": {}, "missing_modules": list(REQUIRED_PERL_MODULES)}

    try:
        ver_out = subprocess.check_output([perl_bin, "-e", "print $^V"], text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
        ver_out = "unknown"

    modules: Dict[str, bool] = {}
    missing: List[str] = []
    for mod in REQUIRED_PERL_MODULES:
        rc = subprocess.run(
            [perl_bin, f"-M{mod}", "-e", "1"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode
        ok = rc == 0
        modules[mod] = ok
        if not ok:
            missing.append(mod)
    return {"available": True, "version": ver_out, "modules": modules, "missing_modules": missing}


def audit_python_packages() -> Dict[str, bool]:
    return {pkg: importlib.util.find_spec(pkg) is not None for pkg in OPTIONAL_PYTHON_PACKAGES}


def generate_shim_dir(
    target_dir: Path,
    resolved_engines: Sequence[ResolvedEngine],
    memory_budget_bytes: Optional[int] = None,
    repo_root: Optional[Path] = None,
) -> Path:
    """Generate executable shims exposing Kairyu Bio engines under upstream tool names."""
    target_dir.mkdir(parents=True, exist_ok=True)
    budget_flag = format_size_flag(memory_budget_bytes) if memory_budget_bytes else None

    for eng in resolved_engines:
        if eng.source != "kairyu" or not eng.executable:
            continue
        shim_path = target_dir / eng.upstream_name
        lines = ["#!/usr/bin/env bash", "set -euo pipefail"]
        if budget_flag:
            lines.append(f"export KAIRYU_MEMORY_BUDGET={shlex.quote(budget_flag)}")
        if eng.memory_budget_env and budget_flag:
            lines.append(f'export {eng.memory_budget_env}="${{{eng.memory_budget_env}:-{budget_flag}}}"')

        if eng.supports_memory_budget and budget_flag:
            lines.extend(
                [
                    "has_budget=0",
                    'for arg in "$@"; do',
                    '  case "$arg" in',
                    '    --memory-budget|--memory-budget=*) has_budget=1 ;;',
                    "  esac",
                    "done",
                    'if [ "$has_budget" -eq 0 ]; then',
                    f'  exec {shlex.quote(eng.executable)} --memory-budget {shlex.quote(budget_flag)} "$@"',
                    "else",
                    f'  exec {shlex.quote(eng.executable)} "$@"',
                    "fi",
                ]
            )
        else:
            lines.append(f'exec {shlex.quote(eng.executable)} "$@"')

        shim_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        shim_path.chmod(shim_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    # Provide portable timeout shim when host lacks GNU/BSD timeout (e.g. macOS 15)
    if shutil.which("timeout") is None and repo_root is not None:
        helper = repo_root / "bin" / "run_with_timeout.pl"
        if helper.is_file():
            t_shim = target_dir / "timeout"
            t_shim.write_text(
                f"#!/usr/bin/env bash\nexec perl {shlex.quote(str(helper))} \"$@\"\n",
                encoding="utf-8",
            )
            t_shim.chmod(t_shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    return target_dir


def run_doctor(
    memory_budget: str = "auto",
    scratch_budget: str = "auto",
    scratch_dir: Optional[str] = None,
    requested_threads: Optional[int] = None,
    kairyu_bin_dirs: Sequence[Path] = (),
    env: Optional[Mapping[str, str]] = None,
    home_dir: Optional[Path] = None,
    sanitize_paths: bool = True,
) -> Dict[str, object]:
    plan: EdtaResourcePlan = compute_edta_budget(
        memory_budget=memory_budget,
        scratch_dir=scratch_dir,
        scratch_budget=scratch_budget,
        requested_threads=requested_threads,
    )
    resolved = resolve_engines(kairyu_bin_dirs=kairyu_bin_dirs, env=env)
    perl_info = audit_perl_runtime(env=env)
    py_pkgs = audit_python_packages()

    def _fmt(p: Optional[str]) -> Optional[str]:
        return sanitize_display_path(p, home_dir=home_dir) if sanitize_paths else p

    kairyu_engines = []
    external_engines = []
    for e in resolved:
        entry = {
            "upstream_name": e.upstream_name,
            "kairyu_name": e.kairyu_name,
            "role": e.role,
            "source": e.source,
            "executable": _fmt(e.executable),
            "arch": e.arch,
            "arm64_status": e.arm64_status,
            "forwards_memory_budget": bool(e.source == "kairyu" and (e.supports_memory_budget or e.memory_budget_env)),
        }
        if e.category == "kairyu_core":
            kairyu_engines.append(entry)
        else:
            external_engines.append(entry)

    plan_dict = plan.to_dict()
    if sanitize_paths:
        plan_dict["scratch"]["path"] = _fmt(plan.scratch.path)  # type: ignore[index]

    missing_ext = [e["upstream_name"] for e in external_engines if e["source"] == "missing"]
    warnings: List[str] = []
    if perl_info["missing_modules"]:
        warnings.append(f"Missing Perl modules: {', '.join(perl_info['missing_modules'])}")
    if missing_ext:
        warnings.append(
            f"{len(missing_ext)} external TE detector/helper binaries not found on PATH "
            f"({', '.join(missing_ext[:6])}{'...' if len(missing_ext) > 6 else ''})."
        )

    return {
        "package": "kleekaite",
        "version": __version__,
        "upstream": {
            "name": UPSTREAM_NAME,
            "repo": UPSTREAM_REPO,
            "branch": UPSTREAM_BRANCH,
            "tag": UPSTREAM_TAG,
            "commit": UPSTREAM_COMMIT,
            "license": UPSTREAM_LICENSE,
        },
        "host": {
            "system": platform.system(),
            "machine": platform.machine(),
            "python_version": platform.python_version(),
            "logical_cpus": plan.logical_cpus,
            "timeout_native": shutil.which("timeout") is not None,
        },
        "resources": plan_dict,
        "perl": perl_info,
        "python_optional_packages": py_pkgs,
        "kairyu_engines": kairyu_engines,
        "external_te_engines": external_engines,
        "warnings": warnings,
        "status": "ok",
    }
