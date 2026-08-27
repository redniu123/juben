"""Deterministic, external-API-free evaluation tools."""

from diagnosis.evaluation.models import EvaluationFixture, EvaluationReport

__all__ = ["EvaluationFixture", "EvaluationHarness", "EvaluationReport", "load_fixture"]


def __getattr__(name: str):
    if name in {"EvaluationHarness", "load_fixture"}:
        from diagnosis.evaluation.harness import EvaluationHarness, load_fixture

        return {"EvaluationHarness": EvaluationHarness, "load_fixture": load_fixture}[name]
    raise AttributeError(name)
