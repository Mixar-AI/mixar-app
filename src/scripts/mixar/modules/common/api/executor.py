# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Thread pool executor for background HTTP requests.

Manages a pool of daemon threads that execute HTTP requests
without blocking Blender's main thread.
"""

import threading
import time
import uuid
from concurrent.futures import Future
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, Optional

from .constants import DEFAULT_POOL_SIZE
from .core.worker_pool import HTTPWorkerPool


class RequestPriority(Enum):
    """Priority levels for async requests."""

    LOW = 0
    NORMAL = 1
    HIGH = 2


@dataclass
class AsyncRequest:
    """
    Represents an async HTTP request to be executed.

    Attributes:
        request_id: Unique identifier for tracking
        callable: The function to execute (pre-bound with args)
        priority: Execution priority
        callback_id: Optional ID for callback routing
        created_at: Timestamp for timeout tracking
        metadata: Additional data for callback processing
    """

    request_id: str
    callable: Callable[[], Any]
    priority: RequestPriority = RequestPriority.NORMAL
    callback_id: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)


class HTTPExecutor:
    """
    Thread pool executor for background HTTP requests.

    Features:
    - Configurable pool size
    - Daemon threads (auto-terminate with Blender)
    - Request tracking for cancellation
    - Graceful shutdown support
    """

    _instance: Optional["HTTPExecutor"] = None

    def __new__(cls) -> "HTTPExecutor":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
            # Eagerly initialize state (_pool/_lock/_pending_futures) so
            # is_running/pending_count/cancel/stop work before the first
            # explicit start() instead of raising AttributeError.
            cls._instance._initialize()
        return cls._instance

    def _initialize(self) -> None:
        """Initialize executor state."""
        if self._initialized:
            return
        self._pool: Optional[HTTPWorkerPool] = None
        self._pool_size = DEFAULT_POOL_SIZE
        self._pending_futures: Dict[str, Future] = {}
        self._lock = threading.Lock()
        self._shutdown = False
        self._stopped = threading.Event()
        self._initialized = True

    def start(self, pool_size: Optional[int] = None) -> None:
        """
        Start the executor thread pool.

        Args:
            pool_size: Number of worker threads (default: 4)
        """
        self._initialize()

        with self._lock:
            if self._pool is not None:
                return
            if pool_size is not None:
                self._pool_size = pool_size
            self._stopped = threading.Event()
            self._pool = HTTPWorkerPool(max_workers=self._pool_size)
            self._shutdown = False

    def prestart(self) -> None:
        """Warm the request pool before periodic REST status checks can submit."""
        self.start()
        with self._lock:
            if self._pool is not None:
                self._pool.prestart()

    def stop(self, wait: bool = False) -> None:
        """
        Stop the executor and optionally wait for pending requests.

        Args:
            wait: Drain requests and deliver their completion callbacks before
                  returning. If False, cancel queued work and drop completions.
        """
        with self._lock:
            self._shutdown = True
            stopped = self._stopped
            if not wait:
                stopped.set()
            pool, self._pool = self._pool, None
            self._pending_futures.clear()
        if pool is not None:
            pool.shutdown(wait=wait, cancel_futures=not wait)
        # A callback may have started a new pool while the old one drained.
        stopped.set()

    @property
    def is_running(self) -> bool:
        """Check if executor is running."""
        return self._pool is not None and not self._shutdown

    def submit(
        self,
        request: AsyncRequest,
        on_complete: Callable[[str, Any, Optional[Exception]], None],
    ) -> str:
        """
        Submit a request for background execution.

        Args:
            request: The async request to execute
            on_complete: Callback invoked when request completes
                        Signature: (request_id, result, exception)

        Returns:
            Request ID for tracking/cancellation

        Raises:
            RuntimeError: If executor is not running
        """
        # Capture this lifecycle: restarting the singleton must not re-enable
        # callbacks from a request that was still running when stop() returned.
        with self._lock:
            if not self.is_running:
                raise RuntimeError("HTTPExecutor is not running. Call start() first.")
            stopped = self._stopped
            future = self._pool.submit(request.callable)
            self._pending_futures[request.request_id] = future

        def _complete(completed):
            with self._lock:
                if self._pending_futures.get(request.request_id) is completed:
                    self._pending_futures.pop(request.request_id)
            if stopped.is_set() or completed.cancelled():
                return
            try:
                result = completed.result()
            except Exception as exc:
                on_complete(request.request_id, None, exc)
            else:
                on_complete(request.request_id, result, None)

        # add_done_callback also handles a request finishing before registration.
        future.add_done_callback(_complete)
        return request.request_id

    def cancel(self, request_id: str) -> bool:
        """
        Attempt to cancel a pending request.

        Args:
            request_id: ID of request to cancel

        Returns:
            True if cancelled, False if already running/completed
        """
        with self._lock:
            future = self._pending_futures.pop(request_id, None)

        if future is not None:
            return future.cancel()
        return False

    def pending_count(self) -> int:
        """Get number of pending requests."""
        with self._lock:
            return len(self._pending_futures)

    @classmethod
    def reset(cls) -> None:
        """Reset the singleton instance."""
        if cls._instance is not None:
            cls._instance.stop(wait=False)
            cls._instance._initialized = False
            cls._instance._initialize()


def get_executor() -> HTTPExecutor:
    """Get the global HTTPExecutor singleton."""
    return HTTPExecutor()


def start_executor(pool_size: Optional[int] = None) -> HTTPExecutor:
    """Start and return the global executor."""
    executor = get_executor()
    executor.start(pool_size)
    return executor


def stop_executor(wait: bool = False) -> None:
    """Stop the global executor."""
    get_executor().stop(wait)
