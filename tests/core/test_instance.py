from __future__ import annotations

from pathlib import Path

import pytest

from tokenplatform.core import AppPaths
from tokenplatform.core.instance import InstanceAlreadyRunningError, InstanceLock


class TestInstanceLock:
    def test_different_project_roots_can_hold_locks_simultaneously(self, tmp_path: Path) -> None:
        first_paths = AppPaths(project_root=tmp_path / "first", app_name="Worker")
        second_paths = AppPaths(project_root=tmp_path / "second", app_name="Worker")

        with InstanceLock(first_paths), InstanceLock(second_paths):
            pass

    def test_same_project_root_contends_for_same_lock(self, tmp_path: Path) -> None:
        paths = AppPaths(project_root=tmp_path / "workspace", app_name="Worker")

        with (
            InstanceLock(paths),
            pytest.raises(InstanceAlreadyRunningError, match="Worker is already running"),
            InstanceLock(paths),
        ):
            pass

    def test_filesystem_errors_are_not_reported_as_duplicate_instance(self, tmp_path: Path) -> None:
        occupied = tmp_path / "occupied"
        occupied.write_text("occupied", encoding="utf-8")
        paths = AppPaths(project_root=occupied, app_name="Worker")

        with pytest.raises(FileExistsError), InstanceLock(paths):
            pass
