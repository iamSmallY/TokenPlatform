from __future__ import annotations

import sys
from pathlib import Path

import pytest
from platformdirs import user_data_dir, user_log_dir
from pytest_mock import MockerFixture

import tokenplatform
from tokenplatform.core import AppPaths


class TestAppPaths:
    def test_explicit_project_root_resolves_data_and_log_directories(self, tmp_path: Path) -> None:
        paths = AppPaths(project_root=tmp_path)
        assert paths.is_packaged is False
        assert paths.data_dir == tmp_path / "data"
        assert paths.log_dir == tmp_path / "logs"
        assert not paths.data_dir.exists()
        assert not paths.log_dir.exists()

    def test_relative_project_root_resolves_to_absolute_path_stable_across_chdir(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        paths = AppPaths(project_root=Path("relative-root"))
        other = tmp_path / "other"
        other.mkdir()
        monkeypatch.chdir(other)
        resolved_root = (tmp_path / "relative-root").resolve()
        assert paths.project_root == resolved_root
        assert resolved_root.is_absolute()
        assert paths.data_dir == resolved_root / "data"
        assert paths.log_dir == resolved_root / "logs"

    def test_explicit_project_root_wins_over_frozen_mode(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        paths = AppPaths(project_root=tmp_path)
        assert paths.is_packaged is True
        assert paths.data_dir == tmp_path / "data"
        assert paths.log_dir == tmp_path / "logs"

    def test_source_tree_detection_is_independent_of_cwd(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        source_root = tmp_path / "checkout"
        package_file = source_root / "src" / "tokenplatform" / "__init__.py"
        package_file.parent.mkdir(parents=True)
        (source_root / "pyproject.toml").write_text("[project]\nname = 'TokenPlatform'\n", encoding="utf-8")
        unrelated_cwd = tmp_path / "unrelated"
        unrelated_cwd.mkdir()
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setattr(tokenplatform, "__file__", str(package_file))
        monkeypatch.chdir(unrelated_cwd)
        paths = AppPaths()
        assert paths.is_packaged is False
        assert paths.data_dir == source_root / "data"
        assert paths.log_dir == source_root / "logs"

    def test_source_root_is_resolved_once_per_instance(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        source_root = tmp_path / "checkout"
        package_file = source_root / "src" / "tokenplatform" / "__init__.py"
        package_file.parent.mkdir(parents=True)
        (source_root / "pyproject.toml").write_text("[project]\nname = 'TokenPlatform'\n", encoding="utf-8")
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setattr(tokenplatform, "__file__", str(package_file))
        paths = AppPaths()
        installed_file = tmp_path / "site-packages" / "tokenplatform" / "__init__.py"
        monkeypatch.setattr(tokenplatform, "__file__", str(installed_file))
        assert paths.is_packaged is False
        assert paths.data_dir == source_root / "data"
        assert paths.log_dir == source_root / "logs"

    def test_repository_checkout_defaults_to_project_directories(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.chdir(tmp_path)
        paths = AppPaths()
        assert paths.is_packaged is False
        assert paths.data_dir.name == "data"
        assert paths.log_dir.name == "logs"
        assert (paths.data_dir.parent / "pyproject.toml").is_file()
        assert paths.data_dir.parent == paths.log_dir.parent

    def test_frozen_app_uses_platform_user_directories(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        paths = AppPaths(app_name="CustomApp")
        assert paths.is_packaged is True
        assert paths.data_dir == Path(user_data_dir("CustomApp", appauthor=False))
        assert paths.log_dir == Path(user_log_dir("CustomApp", appauthor=False))

    def test_wheel_install_inside_foreign_src_project_uses_user_directories(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        foreign_root = tmp_path / "other"
        package_file = (
            foreign_root / "src" / "tool" / ".venv" / "Lib" / "site-packages" / "tokenplatform" / "__init__.py"
        )
        package_file.parent.mkdir(parents=True)
        (foreign_root / "pyproject.toml").write_text("[project]\nname = 'other'\n", encoding="utf-8")
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setattr(tokenplatform, "__file__", str(package_file))
        paths = AppPaths()
        assert paths.is_packaged is False
        assert paths.data_dir == Path(user_data_dir("TokenPlatform", appauthor=False))
        assert paths.log_dir == Path(user_log_dir("TokenPlatform", appauthor=False))
        assert foreign_root not in paths.data_dir.parents
        assert foreign_root not in paths.log_dir.parents

    def test_package_under_src_without_pyproject_uses_user_directories(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        package_file = tmp_path / "src" / "tokenplatform" / "__init__.py"
        package_file.parent.mkdir(parents=True)
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setattr(tokenplatform, "__file__", str(package_file))
        paths = AppPaths()
        assert paths.is_packaged is False
        assert paths.data_dir == Path(user_data_dir("TokenPlatform", appauthor=False))
        assert paths.log_dir == Path(user_log_dir("TokenPlatform", appauthor=False))

    def test_missing_package_file_inside_src_project_uses_user_directories(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project_root = tmp_path / "checkout"
        package_file = project_root / "src" / "tokenplatform" / "__init__.py"
        package_file.parent.mkdir(parents=True)
        (project_root / "pyproject.toml").write_text("[project]\nname = 'TokenPlatform'\n", encoding="utf-8")
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.setattr(tokenplatform, "__file__", None)
        monkeypatch.chdir(project_root)
        paths = AppPaths()
        assert paths.is_packaged is False
        assert paths.data_dir == Path(user_data_dir("TokenPlatform", appauthor=False))
        assert paths.log_dir == Path(user_log_dir("TokenPlatform", appauthor=False))
        assert project_root not in paths.data_dir.parents
        assert project_root not in paths.log_dir.parents
        assert not (project_root / "data").exists()
        assert not (project_root / "logs").exists()

    def test_instance_lock_path_uses_project_root_and_frozen_user_directory(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        mocker: MockerFixture,
    ) -> None:
        user_data_root = tmp_path / "user-data"
        mocker.patch("tokenplatform.core.paths.user_data_dir", return_value=str(user_data_root))
        first_paths = AppPaths(project_root=tmp_path / "first", app_name="Worker")
        second_paths = AppPaths(project_root=tmp_path / "second", app_name="Worker")
        first_lock_path = first_paths.instance_lock_path
        second_lock_path = second_paths.instance_lock_path
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        frozen_lock_path = AppPaths(app_name="Worker").instance_lock_path

        assert first_lock_path == tmp_path / "first" / "instance.lock"
        assert second_lock_path == tmp_path / "second" / "instance.lock"
        assert first_lock_path != second_lock_path
        assert frozen_lock_path == user_data_root / "instance.lock"
        assert not (tmp_path / "first").exists()
        assert not (tmp_path / "second").exists()
        assert not user_data_root.exists()
