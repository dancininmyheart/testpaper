from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    # AnalysisWorkflowResult lives in workflows.analysis_workflow; imported
    # lazily here to avoid a circular import at module load (ports ⟷
    # workflows). The Protocol only needs it for type-checking, never runtime.
    from backend.application.workflows.analysis_workflow import AnalysisWorkflowResult


@runtime_checkable
class AnalysisRunner(Protocol):
    """Seam between AnalysisService and the analysis pipeline.

    Historically AnalysisService carried two references (``runner: Any`` for the
    legacy DemoService and ``workflow: AnalysisWorkflow`` for the v2 path) — a
    transitional state from the ongoing DemoService → AnalysisWorkflow migration.
    This protocol collapses the two into a single abstraction so that:

    - ``AnalysisService`` exposes exactly one ``runner: AnalysisRunner`` field.
    - ``AnalysisWorkflow`` (v2) and ``LegacyAnalysisAdapter`` (v1) both
      implement the same interface and are interchangeable.
    - A config switch in ``app_context.build`` selects which one to install
      without touching ``AnalysisService``.

    The shape mirrors ``AnalysisWorkflow.run`` because that is the richer
    contract (it returns ``stage_logs`` + ``pipeline_context``). The legacy
    adapter wraps its simpler ``dict`` result in the same shape.
    """

    def run(self, payload: dict[str, Any]) -> AnalysisWorkflowResult:
        """Execute the full analysis pipeline for a single job's payload."""
        ...
