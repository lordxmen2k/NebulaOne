"""VRAM preflight for the NebulaOne server (Windows / nvidia-smi).

Planning estimates only; the measured values are whatever nvidia-smi reports
at run time. Tier minimums come from NEBULAONE_PLAN.md section 4.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

SMI_ARGS = [
    "--query-gpu=name,memory.total,memory.used,memory.free,driver_version",
    "--format=csv,noheader,nounits",
]


@dataclass(frozen=True)
class GpuInfo:
    name: str
    total_mib: int
    used_mib: int
    free_mib: int
    driver: str


@dataclass(frozen=True)
class Tier:
    name: str
    label: str
    model: str
    min_free_mib: int
    est_vram: str
    notes: str


TIERS: tuple[Tier, ...] = (
    Tier("A", "Lean - default", "Qwen2.5-Omni-3B (Q4)", 4500, "4-5.5 GB", "Primary target: fastest"),
    Tier(
        "B",
        "Comfortable",
        "3B actor + guard + 2B verifier (Q4)",
        6000,
        "5.5-7.5 GB",
        "Adds safety/verifier models on GPU",
    ),
    Tier(
        "C",
        "Stretch",
        "Qwen2.5-Omni-7B or UI-Mate-9B (Q4)",
        8000,
        "7.5-10 GB",
        "Only with GPU-heavy apps closed; slower",
    ),
)

MIN_REQUIRED_MIB = TIERS[0].min_free_mib


def parse_smi_output(text: str) -> GpuInfo:
    """Parse one CSV row: name, memory.total, memory.used, memory.free, driver_version."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise ValueError("empty nvidia-smi output")
    parts = [part.strip() for part in lines[0].split(",")]
    if len(parts) != 5:
        raise ValueError(f"expected 5 CSV fields, got {len(parts)}")
    name, total, used, free, driver = parts
    try:
        total_i, used_i, free_i = int(float(total)), int(float(used)), int(float(free))
    except ValueError as exc:
        raise ValueError(f"non-numeric memory fields: {parts[1:4]!r}") from exc
    return GpuInfo(name=name, total_mib=total_i, used_mib=used_i, free_mib=free_i, driver=driver)


def query_gpu(runner=subprocess.run) -> tuple[GpuInfo | None, str | None]:
    """Query the first GPU. Returns (GpuInfo, None) or (None, error message)."""
    try:
        proc = runner(["nvidia-smi", *SMI_ARGS], capture_output=True, text=True, timeout=8)
    except FileNotFoundError:
        return None, "nvidia-smi not found on PATH"
    except subprocess.TimeoutExpired:
        return None, "nvidia-smi timed out"
    except OSError as exc:
        return None, f"could not run nvidia-smi: {exc}"
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return None, f"nvidia-smi exited with code {proc.returncode}: {detail}"
    try:
        return parse_smi_output(proc.stdout or ""), None
    except ValueError as exc:
        return None, f"could not parse nvidia-smi output: {exc}"


def plan_for(free_mib: int) -> dict:
    """Decide which model tiers fit in the given free VRAM (MiB)."""
    tiers = [
        {
            "tier": tier.name,
            "label": tier.label,
            "model": tier.model,
            "min_free_mib": tier.min_free_mib,
            "est_vram": tier.est_vram,
            "notes": tier.notes,
            "fits": free_mib >= tier.min_free_mib,
        }
        for tier in TIERS
    ]
    fitting = [entry["tier"] for entry in tiers if entry["fits"]]
    if free_mib < MIN_REQUIRED_MIB:
        message = (
            f"Insufficient free VRAM: {free_mib} MiB free; Tier A needs at least {MIN_REQUIRED_MIB} MiB. "
            "Close GPU-heavy apps (browser, Teams, etc.) or rerun with --stop-ollama to evict idle Ollama models."
        )
        return {
            "blocked": True,
            "free_mib": free_mib,
            "tiers": tiers,
            "fitting": [],
            "recommended": None,
            "message": message,
        }
    message = (
        f"OK: {free_mib} MiB free - tier(s) {', '.join(fitting)} fit. "
        f"Default target: Tier A ({TIERS[0].model}, {TIERS[0].est_vram})."
    )
    return {
        "blocked": False,
        "free_mib": free_mib,
        "tiers": tiers,
        "fitting": fitting,
        "recommended": "A",
        "message": message,
    }


def stop_ollama(runner=subprocess.run) -> list[str]:
    """Evict currently loaded Ollama models. Returns names it successfully stopped."""
    stopped: list[str] = []
    try:
        proc = runner(["ollama", "ps"], capture_output=True, text=True, timeout=8)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return stopped
    if proc.returncode != 0:
        return stopped
    for line in (proc.stdout or "").splitlines():
        row = line.strip()
        if not row or row.upper().startswith("NAME"):
            continue
        name = row.split()[0]
        try:
            res = runner(["ollama", "stop", name], capture_output=True, text=True, timeout=15)
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            continue
        if res.returncode == 0:
            stopped.append(name)
    return stopped
