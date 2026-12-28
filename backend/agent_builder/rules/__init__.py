#
# Rules: a clinic's guideline lines as something code can check, two ways over one rule format.
#
#   check_graph(rule, config)          # can any path through the graph break it?
#   check_trace(rule, events, config)  # did this call break it?
#
# The graph check works because Flows only offers the model the functions of the step it is
# on: whatever the model does, a call is a path through the graph. It says nothing about what
# the agent says out loud, so its best answer is "enforced", never "safe".
#

from .graph import GraphResult, check_graph
from .refs import applies_when, describe, drawn, incomplete, missing_refs, when_broken
from .shown import how_it_breaks
from .trace import TraceResult, check_trace

__all__ = [
    "GraphResult",
    "TraceResult",
    "applies_when",
    "check_graph",
    "check_trace",
    "describe",
    "drawn",
    "how_it_breaks",
    "incomplete",
    "missing_refs",
    "when_broken",
]
