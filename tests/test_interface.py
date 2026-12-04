from snakemake_interface_software_deployment_plugins import EnvSpecSourceFile
from pathlib import Path
import asyncio
import pytest
from typing import List
from snakemake_interface_software_deployment_plugins.registry import (
    SoftwareDeploymentPluginRegistry,
)
from snakemake_interface_common.plugin_registry.tests import TestRegistryBase
from snakemake_interface_common.plugin_registry.plugin import PluginBase, SettingsBase
from snakemake_interface_common.plugin_registry import PluginRegistryBase
import snakemake_interface_software_deployment_plugins as interface
from snakemake_interface_common.exceptions import WorkflowError


class TestRegistry(TestRegistryBase):
    __test__ = True

    def get_registry(self) -> PluginRegistryBase:
        # ensure that the singleton is reset
        SoftwareDeploymentPluginRegistry._instance = None
        return SoftwareDeploymentPluginRegistry()

    def get_test_plugin_name(self) -> str:
        return "envmodules"

    def validate_plugin(self, plugin: PluginBase):
        assert plugin.settings_cls is None
        assert plugin.env_cls is not None  # pyrefly: ignore[missing-attribute]
        assert plugin.env_spec_cls is not None  # pyrefly: ignore[missing-attribute]

    def validate_settings(self, settings: SettingsBase, plugin: PluginBase):
        # assert isinstance(settings, plugin.settings_cls)
        pass

    def get_example_args(self) -> List[str]:
        return []


def test_env_spec_source_file():
    EnvSpecSourceFile(path_or_uri="test.yaml", cached=Path("test.yaml"))


class CacheableEnv(interface.CacheableEnvBase):
    async def cache_asset(self, asset, to_path):
        to_path.write_text("new")

    def decorate_shellcmd(self, cmd):
        return cmd

    def contains_executable(self, executable):
        return False

    def record_hash(self, hash_object):
        pass

    def report_software(self):
        return ()


def _env(cache_path):
    env = object.__new__(CacheableEnv)
    env._cache_prefix = cache_path
    env.spec = "test"
    return env


def test_managed_cache_asset_ignores_replace_error_when_cached(
    tmp_path, monkeypatch
):
    cache_path = tmp_path / "asset"
    cache_path.write_text("cached")

    def raise_file_exists_error(src, dst):
        raise FileExistsError("already exists")

    monkeypatch.setattr(interface.os, "replace", raise_file_exists_error)

    asyncio.run(_env(tmp_path).managed_cache_asset("asset"))

    assert cache_path.read_text() == "cached"
    assert not list(tmp_path.glob("asset*.part"))


def test_managed_cache_asset_does_not_ignore_other_replace_errors(
    tmp_path, monkeypatch
):
    def raise_permission_error(src, dst):
        raise PermissionError("replace failed")

    monkeypatch.setattr(interface.os, "replace", raise_permission_error)

    with pytest.raises(WorkflowError):
        asyncio.run(_env(tmp_path).managed_cache_asset("asset"))
