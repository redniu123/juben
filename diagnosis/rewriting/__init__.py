"""Public API for the isolated Phase 3 constrained rewrite loop."""

from diagnosis.rewriting.feedback import FeedbackConflict, HumanFeedbackLedger
from diagnosis.rewriting.models import (
    CandidateFact,
    ComparisonDimension,
    ComparisonPass,
    ConstraintBundle,
    ConstraintReview,
    ConstraintViolation,
    FactOrigin,
    FeedbackDecision,
    FeedbackEntry,
    LockConfirmation,
    PairwiseComparison,
    RewriteCandidate,
    RewriteMode,
    RewriteOperation,
    RewriteReport,
    RewriteRequest,
)

__all__ = [
    "CandidateFact",
    "ComparisonDimension",
    "ComparisonPass",
    "ConstraintBundle",
    "ConstraintReview",
    "ConstraintViolation",
    "DeterministicRewriteLoop",
    "FactOrigin",
    "FeedbackConflict",
    "FeedbackDecision",
    "FeedbackEntry",
    "HumanFeedbackLedger",
    "LockConfirmation",
    "PairwiseComparison",
    "RewriteCandidate",
    "RewriteMode",
    "RewriteOperation",
    "RewriteReport",
    "RewriteRequest",
]


def __getattr__(name: str):
    if name == "DeterministicRewriteLoop":
        from diagnosis.rewriting.pipeline import DeterministicRewriteLoop

        return DeterministicRewriteLoop
    raise AttributeError(name)
