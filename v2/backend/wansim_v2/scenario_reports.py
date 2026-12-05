from __future__ import annotations

from math import ceil
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Thresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_rtt_p95_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    max_loss_percent: float | None = Field(default=None, ge=0, le=100)
    min_http_availability_percent: float | None = Field(default=None, ge=0, le=100)
    max_recovery_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class CollectorRegistration(BaseModel):
    collector_id: UUID
    recovery_phase_index: int | None = Field(default=None, ge=0)
    thresholds: Thresholds = Field(default_factory=Thresholds)


class ScenarioSample(BaseModel):
    sequence: int = Field(ge=0, lt=7200)
    phase_index: int | None = Field(ge=0, le=19)
    phase_elapsed_seconds: float | None = Field(ge=0, allow_inf_nan=False)
    rtt_ms: float | None = Field(ge=0, allow_inf_nan=False)
    http_ok: bool

    @model_validator(mode="after")
    def phase_pair(self) -> ScenarioSample:
        """Exige que el índice y el instante relativo estén presentes juntos."""
        if (self.phase_index is None) != (self.phase_elapsed_seconds is None):
            raise ValueError("La fase y el tiempo relativo deben enviarse juntos.")
        return self


class SampleBatch(BaseModel):
    collector_id: UUID
    samples: list[ScenarioSample] = Field(min_length=1, max_length=100)


class ReportConflict(ValueError):
    pass


def summary(samples: list[dict]) -> dict:
    """Calcula el percentil por rango más cercano y distingue datos ausentes de una pérdida total."""
    rtt = sorted(item["rtt_ms"] for item in samples if item["rtt_ms"] is not None)
    count = len(samples)
    return {
        "samples": count,
        "rtt_p95_ms": rtt[ceil(0.95 * len(rtt)) - 1] if rtt else None,
        "loss_percent": (count - len(rtt)) * 100 / count if count else None,
        "http_availability_percent": sum(item["http_ok"] for item in samples) * 100 / count if count else None,
    }


def build_report(run: dict, registration: dict | None, samples: list[dict]) -> dict:
    """Resume muestras atribuidas y verifica los umbrales una vez restaurada la interfaz."""
    attributed = [sample for sample in samples if sample["phase_index"] is not None]
    profile_phases = run["profile"]["phases"]
    recovery_index = (registration or {}).get("recovery_phase_index")
    if recovery_index is None:
        recovery_index = len(profile_phases) - 1
    by_phase = [
        {"index": index, "name": phase["name"], **summary([sample for sample in attributed if sample["phase_index"] == index])}
        for index, phase in enumerate(profile_phases)
    ]
    recovery_samples = [s for s in attributed if s["phase_index"] == recovery_index]
    had_failure = any(not s["http_ok"] for s in attributed if s["phase_index"] < recovery_index)
    recovered_after = []
    for sample in recovery_samples:
        if not sample["http_ok"]:
            had_failure = True
        elif had_failure:
            recovered_after.append(sample["phase_elapsed_seconds"])
    recovery_seconds = min(recovered_after, default=None)
    recovery_state = "RECOVERED" if recovered_after else "NO_RECOVERY" if had_failure and recovery_samples else "NO_DATA" if not recovery_samples else "NO_FAILURE"

    metrics = summary(attributed)
    targets = (registration or {}).get("thresholds", {})
    checked = []
    for key, metric, minimum in (
        ("max_rtt_p95_ms", "rtt_p95_ms", False),
        ("max_loss_percent", "loss_percent", False),
        ("min_http_availability_percent", "http_availability_percent", True),
        ("max_recovery_seconds", "recovery_seconds", False),
    ):
        limit = targets.get(key)
        if limit is None:
            continue
        value = recovery_seconds if metric == "recovery_seconds" else metrics[metric]
        if value is None:
            passed = False if metric == "recovery_seconds" and recovery_state == "NO_RECOVERY" else None
        else:
            passed = value >= limit if minimum else value <= limit
        checked.append({"criterion": key, "limit": limit, "value": value, "passed": passed})

    if run["status"] == "RUNNING":
        result = "PENDING"
    elif run["status"] != "COMPLETED":
        result = "INCOMPLETE"
    elif any(item["passed"] is False for item in checked):
        result = "FAIL"
    elif any(not item["samples"] for item in by_phase) or any(item["passed"] is None for item in checked):
        result = "INSUFFICIENT_DATA"
    else:
        result = "PASS" if checked else "MEASURED"
    return {
        "run_id": run["id"], "run_status": run["status"], "result": result, "metrics": metrics,
        "phases": by_phase, "recovery_phase_index": recovery_index, "recovery_seconds": recovery_seconds,
        "recovery_status": recovery_state, "criteria": checked, "unattributed_samples": len(samples) - len(attributed),
    }
