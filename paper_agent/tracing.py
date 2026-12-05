"""Shared trace and failure format for the team and replay controllers."""

from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter


_TRACE_OBSERVER = ContextVar("paper_trace_observer", default=None)


@contextmanager
def observe_trace(callback):
    """Observe this request only; existing tools and controller contracts stay unchanged."""
    token = _TRACE_OBSERVER.set(callback)
    try:
        yield
    finally:
        _TRACE_OBSERVER.reset(token)


def _notify(trace):
    callback = _TRACE_OBSERVER.get()
    if callback is not None:
        callback(trace)


def publish_trace(trace):
    """Publish changed observable output while a real model/tool call is in flight."""
    _notify(trace)


class PipelineError(RuntimeError):
    """A pipeline step failed; trace includes earlier successful calls."""

    def __init__(self, message: str, trace: list[dict]):
        super().__init__(message)
        self.trace = trace


@contextmanager
def trace_step(trace, tool, **inputs):
    event = {"tool": tool, "inputs": inputs, "status": "running"}
    trace.append(event)
    start = perf_counter()
    _notify(trace)
    try:
        yield event
        event["status"] = "ok"
    except Exception as exc:
        event.update(status="error", error_type=type(exc).__name__, error=str(exc))
        raise PipelineError(f"{tool}: {exc}", trace) from exc
    finally:
        event["elapsed_ms"] = round((perf_counter() - start) * 1000, 3)
        _notify(trace)
