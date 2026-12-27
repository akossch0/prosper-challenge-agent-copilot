"""Path search over the agent graph."""

from agent_builder.graph import reachable, successors
from agent_builder.schema import AgentConfig


def _agent():
    edge = lambda fn, target: {"function": fn, "description": "", "target": target}  # noqa: E731
    return AgentConfig.from_dict(
        {
            "name": "G",
            "initial_node": "a",
            "nodes": [
                {"name": "a", "edges": [edge("go", "b"), edge("lost", "nowhere")]},
                {"name": "b", "edges": [edge("back", "a")]},
                {"name": "stop", "end": True},
                {"name": "island", "edges": [edge("in", "a")]},
            ],
            "global_edges": [edge("quit", "stop")],
        }
    )


def test_global_transitions_leave_from_every_step():
    assert successors(_agent()) == {"a": ["b", "stop"], "b": ["a", "stop"], "stop": ["stop"], "island": ["a", "stop"]}
    assert successors(_agent(), include_global=False) == {"a": ["b"], "b": ["a"], "stop": [], "island": ["a"]}


def test_reachable_follows_loops_once_and_misses_islands():
    assert reachable(successors(_agent()), "a") == {"a", "b", "stop"}
    assert reachable(successors(_agent(), include_global=False), "a") == {"a", "b"}
