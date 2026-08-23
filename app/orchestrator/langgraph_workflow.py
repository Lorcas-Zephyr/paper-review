"""LangGraph workflow for AI-planned, collaborative paper review."""

from __future__ import annotations

import asyncio
import logging
import operator
import os
from threading import RLock
from typing import Annotated, Any, Awaitable, Callable, Dict, List, Mapping, Optional, TypedDict, Union

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from agent_registry import AgentRegistry
from blackboard import SharedBlackboard
from planner import AIPlanner, PlanTask

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _status(value: Any) -> str:
    return str(getattr(value, "value", value)).upper()


def _merge_unique(left: Optional[List[str]], right: Optional[List[str]]) -> List[str]:
    return list(dict.fromkeys([*(left or []), *(right or [])]))


class ReviewGraphState(TypedDict, total=False):
    paper_title: str
    paper_content: str
    paper_id: str
    request_id: str
    submission_config: Dict[str, Any]
    plan: Dict[str, Any]
    planner_status: Dict[str, Any]
    task_outcomes: Annotated[List[Dict[str, Any]], operator.add]
    consultation_outcomes: Annotated[List[Dict[str, Any]], operator.add]
    results: Annotated[List[Dict[str, Any]], operator.add]
    completed_task_ids: Annotated[List[str], _merge_unique]
    processed_consultation_ids: Annotated[List[str], _merge_unique]
    graph_trace: Annotated[List[str], operator.add]
    consultation_round: int
    consultation_count: int
    base_report: Dict[str, Any]
    reflection: Optional[Dict[str, Any]]
    final_report: Dict[str, Any]


GraphRoute = Union[str, List[Send]]


class LangGraphWorkflowRunner:
    """Execute the validated AI plan as a LangGraph state graph.

    Agent HTTP contracts, the shared blackboard, and the event bus remain the
    system boundary. LangGraph owns task routing, fan-out/fan-in, consultation
    loops, aggregation, and reflection sequencing.
    """

    def __init__(
        self,
        *,
        agent_endpoints: Dict[str, Dict[str, Any]],
        event_bus: Any,
        call_agent: Callable[..., Awaitable[Dict[str, Any]]],
        aggregate_results: Callable[[List[Dict[str, Any]], str, str, str], Dict[str, Any]],
        run_reflection: Callable[..., Awaitable[Optional[Dict[str, Any]]]],
        merge_reflection: Callable[[Dict[str, Any], Optional[Dict[str, Any]]], Dict[str, Any]],
        max_retries: int = 1,
        planner: Optional[AIPlanner] = None,
    ) -> None:
        self.agent_endpoints = agent_endpoints
        self.event_bus = event_bus
        self.call_agent = call_agent
        self.aggregate_results = aggregate_results
        self.run_reflection = run_reflection
        self.merge_reflection = merge_reflection
        self.max_retries = max(0, int(max_retries))
        self.max_consultations = _env_int("LANGGRAPH_MAX_CONSULTATIONS", 100)
        self.registry = AgentRegistry.from_endpoints(agent_endpoints)
        self.planner = planner or AIPlanner(
            self.registry,
            max_tasks=_env_int("AI_PLANNER_MAX_TASKS", 12),
            max_consultation_rounds=_env_int("AI_PLANNER_MAX_ROUNDS", 3),
            timeout=_env_float("AI_PLANNER_TIMEOUT", 45.0),
        )
        self.backend = "langgraph"
        self._blackboards: Dict[str, SharedBlackboard] = {}
        self._blackboards_lock = RLock()
        self.graph = self._build_graph()

    def _build_graph(self):
        graph = StateGraph(ReviewGraphState)
        graph.add_node("plan", self._plan_node)
        graph.add_node("run_agent", self._run_agent_node)
        graph.add_node("commit_agents", self._commit_agents_node)
        graph.add_node("run_consultation", self._run_consultation_node)
        graph.add_node("commit_consultations", self._commit_consultations_node)
        graph.add_node("aggregate", self._aggregate_node)
        graph.add_node("reflection", self._reflection_node)
        graph.add_node("finalize", self._finalize_node)

        graph.add_edge(START, "plan")
        graph.add_conditional_edges("plan", self._route_work)
        graph.add_edge("run_agent", "commit_agents")
        graph.add_conditional_edges("commit_agents", self._route_work)
        graph.add_edge("run_consultation", "commit_consultations")
        graph.add_conditional_edges("commit_consultations", self._route_work)
        graph.add_edge("aggregate", "reflection")
        graph.add_edge("reflection", "finalize")
        graph.add_edge("finalize", END)
        return graph.compile(name="paper-review-langgraph")

    async def run(
        self,
        *,
        paper_title: str,
        paper_content: str,
        paper_id: str,
        request_id: str,
        submission_config: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        cfg = submission_config if isinstance(submission_config, dict) else {}
        self.event_bus.reset_request(request_id)
        board = SharedBlackboard(
            paper_id=paper_id,
            request_id=request_id,
            paper_context={"title": paper_title, "content_length": len(paper_content or "")},
        )
        with self._blackboards_lock:
            self._blackboards[request_id] = board

        initial_state: ReviewGraphState = {
            "paper_title": paper_title,
            "paper_content": paper_content,
            "paper_id": paper_id,
            "request_id": request_id,
            "submission_config": cfg,
            "task_outcomes": [],
            "consultation_outcomes": [],
            "results": [],
            "completed_task_ids": [],
            "processed_consultation_ids": [],
            "graph_trace": [],
            "consultation_round": 0,
            "consultation_count": 0,
        }
        try:
            state = await self.graph.ainvoke(
                initial_state,
                config={
                    "configurable": {"thread_id": request_id},
                    "recursion_limit": _env_int("LANGGRAPH_RECURSION_LIMIT", 80),
                },
            )
            all_results = list(state.get("results") or [])
            return {
                "all_results": all_results,
                "primary_results": [result for result in all_results if not result.get("is_consultation")],
                "aggregated_report": state["final_report"],
                "plan": state.get("plan") or {},
                "planner_status": state.get("planner_status") or {},
                "round": int(state.get("consultation_round", 0) or 0),
                "consultation_count": int(state.get("consultation_count", 0) or 0),
                "scheduler_backend": self.backend,
            }
        finally:
            with self._blackboards_lock:
                self._blackboards.pop(request_id, None)

    async def _plan_node(self, state: ReviewGraphState) -> Dict[str, Any]:
        plan = await self.planner.plan(
            paper_title=state["paper_title"],
            paper_content=state["paper_content"],
            paper_id=state["paper_id"],
            request_id=state["request_id"],
            config=state.get("submission_config"),
        )
        return {
            "plan": plan.as_dict(),
            "planner_status": dict(self.planner.last_metadata),
            "graph_trace": ["plan"],
        }

    def _route_work(self, state: ReviewGraphState) -> GraphRoute:
        plan = state.get("plan") or {}
        tasks = list(plan.get("tasks") or [])
        completed = set(state.get("completed_task_ids") or [])
        remaining = [task for task in tasks if str(task.get("task_id")) not in completed]
        ready = [
            task
            for task in remaining
            if all(str(dep) in completed for dep in task.get("depends_on", []))
        ]
        if ready:
            ready.sort(key=lambda item: str(item.get("task_id")))
            return [Send("run_agent", self._agent_payload(state, task)) for task in ready]
        if remaining:
            unresolved = [str(task.get("task_id")) for task in remaining]
            raise RuntimeError(f"validated LangGraph plan became unschedulable: {unresolved}")

        allowed_rounds = int(plan.get("consultation_rounds", 0) or 0)
        current_round = int(state.get("consultation_round", 0) or 0)
        current_count = int(state.get("consultation_count", 0) or 0)
        processed = set(state.get("processed_consultation_ids") or [])
        board = self._board_for(state["request_id"])
        open_requests = [
            request
            for request in board.snapshot().get("consultation_requests", [])
            if request.get("status") == "open"
            and request.get("request_id") not in processed
            and self.registry.contains(str(request.get("to_agent") or ""))
        ]
        available = max(0, self.max_consultations - current_count)
        if current_round < allowed_rounds and open_requests and available:
            return [
                Send("run_consultation", self._consultation_payload(state, request))
                for request in open_requests[:available]
            ]
        return "aggregate"

    def _agent_payload(self, state: ReviewGraphState, task: Mapping[str, Any]) -> Dict[str, Any]:
        agent = str(task.get("agent") or "")
        board = self._board_for(state["request_id"])
        return {
            "task": dict(task),
            "paper_title": state["paper_title"],
            "paper_content": state["paper_content"],
            "paper_id": state["paper_id"],
            "request_id": state["request_id"],
            "submission_config": dict(state.get("submission_config") or {}),
            "blackboard_context": board.context_for_agent(agent),
            "interaction_events": self.event_bus.get_events_for_agent(agent, state["request_id"]),
        }

    def _consultation_payload(self, state: ReviewGraphState, request: Mapping[str, Any]) -> Dict[str, Any]:
        target = str(request.get("to_agent") or "")
        task = PlanTask(
            task_id=f"consult-{request.get('request_id')}",
            agent=target,
            objective=str(request.get("question") or request.get("topic") or "Answer the consultation request"),
            depends_on=[],
            required=False,
            max_retries=1,
        )
        payload = self._agent_payload(state, task.as_dict())
        payload["consultation_request"] = dict(request)
        return payload

    async def _run_agent_node(self, payload: Mapping[str, Any]) -> Dict[str, Any]:
        task = self._task_from_dict(payload["task"])
        result = await self._call_task(task, payload)
        result.setdefault("agent_name", task.agent)
        result["task_id"] = task.task_id
        result["objective"] = task.objective
        return {
            "task_outcomes": [{"task": task.as_dict(), "result": result}],
            "graph_trace": [f"agent:{task.task_id}"],
        }

    async def _run_consultation_node(self, payload: Mapping[str, Any]) -> Dict[str, Any]:
        task = self._task_from_dict(payload["task"])
        request = dict(payload.get("consultation_request") or {})
        result = await self._call_task(task, payload)
        result.setdefault("agent_name", task.agent)
        result.update(
            {
                "task_id": task.task_id,
                "objective": task.objective,
                "is_consultation": True,
                "consultation_request_id": request.get("request_id"),
            }
        )
        return {
            "consultation_outcomes": [{"task": task.as_dict(), "request": request, "result": result}],
            "graph_trace": [f"consultation:{request.get('request_id')}"],
        }

    async def _call_task(self, task: PlanTask, payload: Mapping[str, Any]) -> Dict[str, Any]:
        spec = self.registry.get(task.agent)
        agent_config = dict(spec.config)
        agent_config.setdefault("timeout", spec.timeout)
        runtime_config = dict(payload.get("submission_config") or {})
        runtime_config["_planner_task"] = task.as_dict()
        runtime_config["_blackboard_context"] = dict(payload.get("blackboard_context") or {})
        if payload.get("consultation_request"):
            runtime_config["_consultation_request"] = dict(payload["consultation_request"])

        retry_limit = min(max(0, task.max_retries), self.max_retries)
        last: Dict[str, Any] = {
            "agent_name": task.agent,
            "status": "FAILED",
            "error": "agent not executed",
        }
        for attempt in range(retry_limit + 1):
            try:
                value = await self.call_agent(
                    task.agent,
                    agent_config,
                    payload["paper_title"],
                    payload["paper_content"],
                    payload["paper_id"],
                    payload["request_id"],
                    runtime_config,
                    list(payload.get("interaction_events") or []),
                )
                last = dict(value or {})
            except Exception as exc:
                last = {"agent_name": task.agent, "status": "FAILED", "error": str(exc)}
            last["attempt_count"] = attempt + 1
            if _status(last.get("status")) == "SUCCESS":
                break
            if attempt < retry_limit:
                await asyncio.sleep(min(0.5 * (attempt + 1), 2.0))
        return last

    def _commit_agents_node(self, state: ReviewGraphState) -> Dict[str, Any]:
        completed = set(state.get("completed_task_ids") or [])
        new_ids: List[str] = []
        new_results: List[Dict[str, Any]] = []
        for outcome in state.get("task_outcomes") or []:
            task = self._task_from_dict(outcome["task"])
            if task.task_id in completed or task.task_id in new_ids:
                continue
            result = dict(outcome.get("result") or {})
            new_ids.append(task.task_id)
            new_results.append(result)
            self._publish_result(task, result, state["paper_id"], state["request_id"])
        return {
            "completed_task_ids": new_ids,
            "results": new_results,
            "graph_trace": ["commit_agents"],
        }

    def _commit_consultations_node(self, state: ReviewGraphState) -> Dict[str, Any]:
        processed = set(state.get("processed_consultation_ids") or [])
        new_ids: List[str] = []
        new_results: List[Dict[str, Any]] = []
        board = self._board_for(state["request_id"])
        for outcome in state.get("consultation_outcomes") or []:
            request = dict(outcome.get("request") or {})
            request_id = str(request.get("request_id") or "")
            if not request_id or request_id in processed or request_id in new_ids:
                continue
            task = self._task_from_dict(outcome["task"])
            result = dict(outcome.get("result") or {})
            board.respond_consultation(request_id=request_id, from_agent=task.agent, answer=result)
            self._publish_result(
                task,
                result,
                state["paper_id"],
                state["request_id"],
                event_type="agent.consultation_response",
            )
            new_ids.append(request_id)
            new_results.append(result)
        return {
            "processed_consultation_ids": new_ids,
            "results": new_results,
            "consultation_round": int(state.get("consultation_round", 0) or 0) + (1 if new_ids else 0),
            "consultation_count": int(state.get("consultation_count", 0) or 0) + len(new_ids),
            "graph_trace": ["commit_consultations"],
        }

    def _publish_result(
        self,
        task: PlanTask,
        result: Dict[str, Any],
        paper_id: str,
        request_id: str,
        *,
        event_type: Optional[str] = None,
    ) -> None:
        board = self._board_for(request_id)
        status = _status(result.get("status"))
        board.add_finding(
            agent=task.agent,
            task_id=task.task_id,
            finding={
                "status": status,
                "score": result.get("score"),
                "audit_level": result.get("audit_level"),
                "comment": result.get("comment"),
                "suggestion": result.get("suggestion"),
                "error": result.get("error"),
            },
            evidence=result.get("evidence") if isinstance(result.get("evidence"), list) else None,
        )
        requests = result.get("consultation_requests") if isinstance(result.get("consultation_requests"), list) else []
        for request in requests:
            if not isinstance(request, Mapping):
                continue
            target = str(request.get("to_agent") or "").strip()
            if target and self.registry.contains(target):
                board.request_consultation(
                    from_agent=task.agent,
                    to_agent=target,
                    topic=str(request.get("topic") or "peer review"),
                    question=str(request.get("question") or "Please review this finding."),
                    payload=dict(request.get("payload") or {}),
                    task_id=task.task_id,
                )
        self.event_bus.publish(
            event_type=event_type or f"agent.findings.{task.agent}",
            request_id=request_id,
            paper_id=paper_id,
            producer_agent=task.agent,
            payload={
                "task_id": task.task_id,
                "status": status,
                "score": result.get("score"),
                "audit_level": result.get("audit_level"),
                "comment": result.get("comment"),
                "suggestion": result.get("suggestion"),
                "consultation_requests": requests,
            },
            trace_id=request_id,
            idempotency_key=f"{request_id}:{task.task_id}:{status}",
        )

    def _aggregate_node(self, state: ReviewGraphState) -> Dict[str, Any]:
        primary_results = [result for result in state.get("results", []) if not result.get("is_consultation")]
        base_report = self.aggregate_results(
            primary_results,
            state["paper_title"],
            state["request_id"],
            state["paper_id"],
        )
        return {"base_report": base_report, "graph_trace": ["aggregate"]}

    async def _reflection_node(self, state: ReviewGraphState) -> Dict[str, Any]:
        cfg = state.get("submission_config") or {}
        raw_dialogue = cfg.get("enable_mentor_dialogue")
        reflection_enable_dialogue = None if raw_dialogue is None else bool(raw_dialogue)
        primary_results = [result for result in state.get("results", []) if not result.get("is_consultation")]
        reflection = await self.run_reflection(
            state["paper_id"],
            state["paper_title"],
            state["paper_content"],
            primary_results,
            self.agent_endpoints,
            enable_dialogue=reflection_enable_dialogue,
        )
        return {"reflection": reflection, "graph_trace": ["reflection"]}

    def _finalize_node(self, state: ReviewGraphState) -> Dict[str, Any]:
        merged = self.merge_reflection(state["base_report"], state.get("reflection"))
        trace = [*(state.get("graph_trace") or []), "finalize"]
        merged["agent_events"] = self.event_bus.snapshot(state["request_id"])
        merged["blackboard"] = self._board_for(state["request_id"]).snapshot()
        merged["plan"] = state.get("plan") or {}
        merged["planner_metadata"] = state.get("planner_status") or {}
        merged["runtime"] = {
            "framework": "langgraph",
            "rounds": int(state.get("consultation_round", 0) or 0),
            "consultation_count": int(state.get("consultation_count", 0) or 0),
            "completed_tasks": list(state.get("completed_task_ids") or []),
            "graph_trace": trace,
        }
        merged["scheduler_backend"] = self.backend
        return {"final_report": merged, "graph_trace": ["finalize"]}

    def _board_for(self, request_id: str) -> SharedBlackboard:
        with self._blackboards_lock:
            board = self._blackboards.get(request_id)
        if board is None:
            raise RuntimeError(f"blackboard is not available for request {request_id}")
        return board

    @staticmethod
    def _task_from_dict(raw: Mapping[str, Any]) -> PlanTask:
        return PlanTask(
            task_id=str(raw.get("task_id") or ""),
            agent=str(raw.get("agent") or ""),
            objective=str(raw.get("objective") or ""),
            depends_on=[str(item) for item in raw.get("depends_on", [])],
            required=bool(raw.get("required", True)),
            max_retries=int(raw.get("max_retries", 1) or 0),
        )
