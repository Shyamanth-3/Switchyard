"""LangGraph chain with a human-review pause."""

from langgraph.graph.state import CompiledStateGraph

from procurement_core.service.app_service import AppService


def build_graph(service: AppService) -> CompiledStateGraph:
    """Build the graph with the SQLite checkpointer."""
    raise NotImplementedError
