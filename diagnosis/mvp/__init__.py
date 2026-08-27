"""Public API for the isolated Phase 2 evidence diagnosis MVP."""

from diagnosis.mvp.models import (
    ConsensusIssue,
    CounterReview,
    DiagnosticChain,
    DiagnosticMVPReport,
    EvidenceBoundStatement,
    ExpertFinding,
    ExpertPerspective,
    ExpertRun,
    IssuePriority,
)
__all__ = [
    "ConsensusIssue",
    "CounterReview",
    "DeterministicDiagnosticMVP",
    "DiagnosticChain",
    "DiagnosticMVPReport",
    "EvidenceBoundStatement",
    "ExpertFinding",
    "ExpertPerspective",
    "ExpertRun",
    "IssuePriority",
]


def __getattr__(name: str):
    if name == "DeterministicDiagnosticMVP":
        from diagnosis.mvp.pipeline import DeterministicDiagnosticMVP

        return DeterministicDiagnosticMVP
    raise AttributeError(name)
