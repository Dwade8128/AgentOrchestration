"""SDK decorators for agent definitions."""

import asyncio
import functools
import inspect
import logging
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


def task(name: Optional[str] = None, retries: int = 0, timeout: int = 300):
    """Decorator for marking a method as an agent task handler.

    Supports both sync and async functions.  Sync functions are
    automatically dispatched to a thread so they never block the
    event loop.
    """
    def decorator(func: Callable) -> Callable:
        task_name = name or func.__name__
        func.__task_config__ = {
            "name": task_name,
            "retries": retries,
            "timeout": timeout,
        }

        is_async = inspect.iscoroutinefunction(func)

        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            try:
                if is_async:
                    coro = func(*args, **kwargs)
                else:
                    # ── #1145: sync handler → run in thread ──
                    coro = asyncio.to_thread(func, *args, **kwargs)
                result = await asyncio.wait_for(coro, timeout=timeout)
                return result
            except asyncio.TimeoutError:
                raise TimeoutError(
                    f"Task {task_name} timed out after {timeout}s"
                )

        return wrapper
    return decorator


def agent(name: str, version: str = "1.0.0", description: str = ""):
    """Decorator for marking a class as an agent definition."""
    def decorator(cls: type) -> type:
        cls.__agent_config__ = {
            "name": name,
            "version": version,
            "description": description,
        }
        return cls
    return decorator


def on_event(event_type: str):
    """Decorator for marking a method as an event handler."""
    def decorator(func: Callable) -> Callable:
        func.__event_handler__ = event_type

        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            return await func(*args, **kwargs)

        return wrapper
    return decorator
