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
from snakemake_interface_software_deployment_plugins.tests import (
    TestSoftwareDeploymentBase,
)
from types import SimpleNamespace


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


def test_managed_cache_asset_ignores_replace_error_when_cached(tmp_path, monkeypatch):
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


class Deployable(interface.DeployableEnvBase):
    def __init__(self, name, deployment_order, tmp_path, within=None):
        self.deployment_order = deployment_order
        prefix = tmp_path / name
        prefix.mkdir()
        super().__init__(
            spec=SimpleNamespace(
                module=lambda: SimpleNamespace(__name__=name),
            ),
            within=within,
            settings=None,
            shell_executable=interface.ShellExecutable("bash", command_arg="-c"),
            mountpoints=[],
            envvars=set(),
            tempdir=tmp_path,
            cache_prefix=prefix / "cache",
            deployment_prefix=prefix / "deployments",
            pinfile_prefix=prefix / "pinfiles",
        )

    def is_deployment_path_portable(self):
        return True

    async def deploy(self):
        self.deployment_order.append(self.spec.module().__name__)
        self.deployment_path.mkdir(parents=True)

    def remove(self):
        pass

    def decorate_shellcmd(self, cmd):
        return cmd

    def contains_executable(self, executable):
        return False

    def record_hash(self, hash_object):
        pass

    def report_software(self):
        return ()


class DeploymentHarness(TestSoftwareDeploymentBase):
    def __init__(self, env: interface.EnvBase):
        self.env = env

    def _get_env(self, tmp_path):
        return self.env

    def get_env_spec(self):
        raise NotImplementedError

    def get_env_cls(self):
        raise NotImplementedError

    def get_settings(self):
        raise NotImplementedError

    def get_settings_cls(self):
        raise NotImplementedError

    def get_contained_executable(self):
        raise NotImplementedError

    def get_test_cmd(self):
        return "true"


def test_deploy_deploys_within_environment_first(tmp_path):
    deployment_order = []
    within = Deployable("within", deployment_order, tmp_path)
    env = Deployable("env", deployment_order, tmp_path, within=within)

    DeploymentHarness(env)._deploy(env, tmp_path)

    assert deployment_order == ["within", "env"]


class CacheablePinnableDeployable(
    Deployable, interface.CacheableEnvBase, interface.PinnableEnvBase
):
    async def get_cache_assets(self):
        assert isinstance(self.within, Deployable)
        assert self.within.deployment_path.exists()
        return ["asset"]

    async def cache_asset(self, asset, to_path):
        to_path.write_text("asset")

    @classmethod
    def pinfile_extension(cls):
        return ".pin"

    async def pin(self):
        assert isinstance(self.within, Deployable)
        assert self.within.deployment_path.exists()
        self.pinfile.write_text("pin")


@pytest.mark.parametrize("test_method", ["test_cache", "test_pin"])
def test_standalone_cache_and_pin_deploy_within_first(tmp_path, test_method):
    deployment_order = []
    within = Deployable("within", deployment_order, tmp_path)
    env = CacheablePinnableDeployable("env", deployment_order, tmp_path, within=within)
    env.cache_path.mkdir()
    env._pinfile_prefix.mkdir()

    getattr(DeploymentHarness(env), test_method)(tmp_path)

    assert deployment_order == ["within"]


class ExistingEnv(Deployable):
    def is_deployable(self):
        return False

    def decorate_shellcmd(self, cmd):
        return f"({cmd})"

    def run_cmd(self, cmd, **kwargs):
        assert isinstance(self.within, Deployable)
        assert self.within.deployment_path.exists()
        return super().run_cmd(cmd, **kwargs)


def test_shellcmd_deploys_within_first(tmp_path):
    deployment_order = []
    within = Deployable("within", deployment_order, tmp_path)
    env = ExistingEnv("env", deployment_order, tmp_path, within=within)

    DeploymentHarness(env).test_shellcmd(tmp_path)

    assert deployment_order == ["within"]
