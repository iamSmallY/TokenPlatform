from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_data_dir, user_log_dir

import tokenplatform


@dataclass(frozen=True, slots=True)
class AppPaths:
    project_root: Path | None = None
    app_name: str = "TokenPlatform"

    def __post_init__(self) -> None:
        if self.project_root is not None:
            object.__setattr__(self, "project_root", self.project_root.resolve())
            return
        detected = self.source_root()
        if detected is not None:
            object.__setattr__(self, "project_root", detected)

    @property
    def is_packaged(self) -> bool:
        return bool(getattr(sys, "frozen", False))

    @property
    def data_dir(self) -> Path:
        if self.project_root is None:
            return Path(user_data_dir(self.app_name, appauthor=False))
        return self.project_root / "data"

    @property
    def log_dir(self) -> Path:
        if self.project_root is None:
            return Path(user_log_dir(self.app_name, appauthor=False))
        return self.project_root / "logs"

    @property
    def instance_lock_path(self) -> Path:
        if self.project_root is None:
            return self.data_dir / "instance.lock"
        return self.project_root / "instance.lock"

    @staticmethod
    def source_root() -> Path | None:
        if bool(getattr(sys, "frozen", False)):
            return None
        package_file = getattr(tokenplatform, "__file__", None)
        if not isinstance(package_file, str):
            return None
        package_dir = Path(package_file).resolve().parent
        if package_dir.parent.name != "src":
            return None
        project_root = package_dir.parent.parent
        if not (project_root / "pyproject.toml").is_file():
            return None
        return project_root
