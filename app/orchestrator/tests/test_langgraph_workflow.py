import asyncio

from agent_registry import AgentRegistry
from event_bus import EventBus
from langgraph_workflow import LangGraphWorkflowRunner
from planner import AIPlanner


def test_langgraph_runs_dynamic_dag_retries_and_consultations():
    endpoints = {
        "logic_agent": {"group_id": 3, "weight": 1.2},
        "citation_agent": {"group_id": 6, "weight": 1.0},
        "experiment_agent": {"group_id": 5, "weight": 1.1},
    }
    registry = AgentRegistry.from_endpoints(endpoints)
    calls = {"experiment_agent": 0}

    async def fake_planner(_prompt, *_args):
        return {
            "goal": "review_paper",
            "tasks": [
                {"task_id": "logic", "agent": "logic_agent", "objective": "check logic"},
                {"task_id": "citation", "agent": "citation_agent", "objective": "check sources"},
                {
                    "task_id": "experiment",
                    "agent": "experiment_agent",
                    "objective": "check experiments with peer findings",
                    "depends_on": ["logic", "citation"],
                    "max_retries": 1,
                },
            ],
            "consultation_rounds": 1,
        }

    async def call_agent(
        agent_name,
        agent_config,
        paper_title,
        paper_content,
        paper_id,
        request_id,
        submission_config,
        interaction_events,
    ):
        if submission_config.get("_consultation_request"):
            return {"agent_name": agent_name, "status": "SUCCESS", "score": 82, "comment": "consulted"}
        if agent_name == "experiment_agent":
            calls[agent_name] += 1
            assert submission_config["_blackboard_context"]["agent_findings"]
            assert interaction_events
            if calls[agent_name] == 1:
                return {"agent_name": agent_name, "status": "FAILED", "error": "temporary"}
        result = {
            "agent_name": agent_name,
            "group_id": agent_config["group_id"],
            "weight": agent_config["weight"],
            "status": "SUCCESS",
            "score": 80,
            "audit_level": "Pass",
            "comment": "ok",
            "suggestion": "",
        }
        if agent_name == "logic_agent":
            result["consultation_requests"] = [{
                "to_agent": "citation_agent",
                "topic": "claim support",
                "question": "Does the citation support the claim?",
            }]
        return result

    def aggregate_results(results, paper_title, request_id, paper_id):
        return {"paper_id": paper_id, "request_id": request_id, "primary_count": len(results)}

    async def run_reflection(*_args, **_kwargs):
        return {"final_score": 88, "plugin_metadata": {}}

    def merge_reflection(base, reflection):
        return {**base, "reflection": reflection}

    runner = LangGraphWorkflowRunner(
        agent_endpoints=endpoints,
        event_bus=EventBus(subscriptions={name: {"*"} for name in endpoints}),
        call_agent=call_agent,
        aggregate_results=aggregate_results,
        run_reflection=run_reflection,
        merge_reflection=merge_reflection,
        max_retries=1,
        planner=AIPlanner(registry, llm_client=fake_planner),
    )

    result = asyncio.run(
        runner.run(
            paper_title="test",
            paper_content="paper content",
            paper_id="p1",
            request_id="r1",
            submission_config={},
        )
    )

    assert result["scheduler_backend"] == "langgraph"
    assert result["round"] == 1
    assert result["consultation_count"] == 1
    assert calls["experiment_agent"] == 2
    assert len(result["primary_results"]) == 3
    assert any(item.get("is_consultation") for item in result["all_results"])
    assert result["aggregated_report"]["runtime"]["framework"] == "langgraph"
    assert "reflection" in result["aggregated_report"]["runtime"]["graph_trace"]
