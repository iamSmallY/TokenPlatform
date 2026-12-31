from __future__ import annotations

from contextlib import AbstractContextManager
from types import TracebackType
from typing import override

import filelock

from tokenplatform.core.paths import AppPaths


class InstanceAlreadyRunningError(RuntimeError):
    pass


class InstanceLock(AbstractContextManager["InstanceLock"]):
    def __init__(self, paths: AppPaths) -> None:
        self._paths = paths
        self._lock = filelock.FileLock(paths.instance_lock_path, timeout=0, blocking=False, preserve_lock_file=True)

    @override
    def __enter__(self) -> InstanceLock:
        try:
            self._lock.acquire()
        except filelock.Timeout as error:
            message = (
                f"{self._paths.app_name} is already running for the current user; "
                f"another instance holds the lock at {self._lock.lock_file}."
            )
            raise InstanceAlreadyRunningError(message) from error
        return self

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._lock.release()
