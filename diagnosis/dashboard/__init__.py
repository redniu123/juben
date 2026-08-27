"""Public Phase 4 dashboard and regression-management API."""

from diagnosis.dashboard.models import (
    DashboardSnapshot,
    EvaluationCard,
    FeedbackPanel,
    IssueCard,
    ModelEvaluationRun,
    RegressionSampleRevision,
    RegressionStatus,
    ViewerStatePoint,
)
from diagnosis.dashboard.html import render_dashboard_html
from diagnosis.dashboard.projector import DashboardProjector
from diagnosis.dashboard.regression import (
    RegressionConflict,
    RegressionSampleRegistry,
)

__all__ = [
    "DashboardProjector",
    "DashboardSnapshot",
    "EvaluationCard",
    "FeedbackPanel",
    "IssueCard",
    "ModelEvaluationRun",
    "RegressionConflict",
    "RegressionSampleRegistry",
    "RegressionSampleRevision",
    "RegressionStatus",
    "ViewerStatePoint",
    "render_dashboard_html",
]
