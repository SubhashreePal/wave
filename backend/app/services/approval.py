"""Approval interrupts share the patch transaction and never checkpoint source text."""
import hashlib
import json
from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context

from ..core.errors import ApiError


class State(TypedDict, total=False):
    binding: str
    decision: str


def saver(db):
    engine = db.get_bind()
    if engine.dialect.name == "sqlite":  # Disposable offline database only
        if not hasattr(engine, "_approval_test_saver"):
            engine._approval_test_saver = InMemorySaver()
        return engine._approval_test_saver
    # The session has already locked the workspace. No independent commit or
    # connection: cancellation rolls back checkpoint writes and patch together.
    return PostgresSaver(db.connection().connection.driver_connection)


def bind(patch):
    values = [str(patch.id), str(patch.snapshot_id), str(patch.finding_id), patch.commit_sha,
              patch.source_hash, patch.blob_sha, patch.digest, patch.explanation, patch.details, patch.validation]
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def human(state: State):
    choice = interrupt(state["binding"])
    if choice not in ("approved", "rejected"):
        raise ApiError("APPROVAL_CONFLICT")
    return {"decision": choice}


def transition(db, patch, *, start=False, decision=None):
    graph = StateGraph(State)
    graph.add_node("human", human)
    graph.add_edge(START, "human")
    graph.add_edge("human", END)
    flow = graph.compile(checkpointer=saver(db))
    config = {"configurable": {"thread_id": patch.graph_thread_id}}
    binding = bind(patch)
    with tracing_context(enabled=False):
        if start:
            flow.invoke({"binding": binding}, config, durability="sync")
        state = flow.get_state(config)
        expected = patch.approval_status
        if state.values.get("binding") != binding:
            raise ApiError("APPROVAL_CONFLICT")
        if expected == "pending":
            if state.next != ("human",) or len(state.interrupts) != 1 or state.interrupts[0].value != binding:
                raise ApiError("APPROVAL_CONFLICT")
            if decision:
                flow.invoke(Command(resume=decision), config, durability="sync")
                state = flow.get_state(config)
                expected = decision
            else:
                return
        if state.next or state.values != {"binding": binding, "decision": expected}:
            raise ApiError("APPROVAL_CONFLICT")
