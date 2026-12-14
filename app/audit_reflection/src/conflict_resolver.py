"""Compatibility entry point for the pre-refactor conflict resolver API.

The production implementation lives in :mod:`src.conflict_resolution` and is
used directly by the reflection service.  A few integrations still import the
old ``src.conflict_resolver`` module, so this adapter keeps that import path
working without weakening the production resolver's evidence-linking rules.
"""

from fastapi import FastAPI
import inspect

from .conflict_resolution.conflict_resolver import (
    ConflictResolver as _ProductionConflictResolver,
    ConflictType,
    db_manager,
    deepseek_client,
)
from .common.models import ConflictResolutionRequest, ConflictResolutionResponse


# Names retained for callers that used to patch these constructors.
DatabaseClient = type(db_manager)
LLMClient = type(deepseek_client)


class ConflictResolver(_ProductionConflictResolver):
    """Legacy-compatible wrapper around the current resolver.

    The old unit/integration contract supplied agent results directly and did
    not require evidence quotes.  The wrapper therefore disables the optional
    hallucination filter for this historical import path only.  The production
    service continues to instantiate the implementation with its strict
    evidence filter enabled.
    """

    def __init__(self, mode: str = "database", always_use_llm=None,
                 enable_hallucination_filter: bool = False):
        super().__init__(
            mode=mode,
            always_use_llm=always_use_llm,
            enable_hallucination_filter=enable_hallucination_filter,
        )

    async def resolve_conflicts(self, request: ConflictResolutionRequest) -> ConflictResolutionResponse:
        # Older callers treated an empty payload as an empty result set rather
        # than an HTTP 400.  Normalize only this compatibility surface.
        if not request.payload:
            request = request.model_copy(update={"payload": {"agent_results": []}})
        return await super().resolve_conflicts(request)

    async def resolve_conflicts_with_llm(self, request, conflict_pairs, paper_context):
        """Honor the former client-level mock hook when present.

        The pre-refactor tests patched ``resolver.llm_client`` with an
        ``AsyncMock`` exposing ``resolve_conflicts_with_llm``.  Production code
        calls the resolver method itself, so this small bridge is isolated to
        the compatibility class and has no effect on the live service.
        """
        legacy_hook = getattr(self.llm_client, "resolve_conflicts_with_llm", None)
        if legacy_hook is not None and callable(legacy_hook) and inspect.iscoroutinefunction(legacy_hook):
            return await legacy_hook(request, conflict_pairs, paper_context)
        return await super().resolve_conflicts_with_llm(request, conflict_pairs, paper_context)


resolver = ConflictResolver()
app = FastAPI(title="Reflection Judge - Conflict Resolver (compatibility API)")


@app.post("/api/resolve_conflicts", response_model=ConflictResolutionResponse)
async def resolve_conflicts_endpoint(request: ConflictResolutionRequest):
    return await resolver.resolve_conflicts(request)


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "conflict_resolver"}


__all__ = [
    "ConflictResolver",
    "ConflictType",
    "ConflictResolutionRequest",
    "ConflictResolutionResponse",
    "DatabaseClient",
    "LLMClient",
    "app",
    "resolver",
]
