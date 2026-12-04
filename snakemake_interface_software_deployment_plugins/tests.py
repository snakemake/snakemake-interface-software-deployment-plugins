from collections.abc import Set
from typing import Union
from typing import List
from pathlib import Path
from abc import ABC, abstractmethod
import asyncio
from copy import deepcopy
from typing import Optional, Type
import os

import pytest

from snakemake_interface_software_deployment_plugins import (
    CacheableEnvBase,
    DeployableEnvBase,
    EnvBase,
    EnvSpecBase,
    EnvSpecSourceFile,
    PinnableEnvBase,
    ShellExecutable,
    SoftwareReport,
)
from snakemake_interface_software_deployment_plugins.settings import (
    SoftwareDeploymentSettingsBase,
)


_TEST_SDM_NAME = "test-sdm"


class TestSoftwareDeploymentBase(ABC):
    __test__ = False
    shell_executable = ShellExecutable("bash", args=["-l"], command_arg="-c")

    @abstractmethod
    def get_env_spec(self) -> EnvSpecBase:
        """
        If the software deployment provider does not support deployable environments,
        this method should return args for an existing environment spec that can be used
        for testing
        """
        ...

    @abstractmethod
    def get_env_cls(self) -> Type[EnvBase]:
        """
        Return the environment class that should be tested.
        """
        ...

    @abstractmethod
    def get_test_cmd(self) -> str:
        """
        Return a test command that should be executed within the environment
        with exit code 0 (i.e. without error).
        """
        ...

    @abstractmethod
    def get_settings(
        self,
    ) -> Optional[SoftwareDeploymentSettingsBase]: ...

    @abstractmethod
    def get_settings_cls(self) -> Optional[Type[SoftwareDeploymentSettingsBase]]: ...

    @abstractmethod
    def get_contained_executable(self) -> str: ...

    def get_within_cls(self) -> Optional[Type[EnvBase]]:
        return None

    def get_within_spec(self) -> Optional[EnvSpecBase]:
        return None

    def get_within_settings(self) -> Optional[SoftwareDeploymentSettingsBase]:
        return None

    def test_contains_executable(self, tmp_path) -> None:
        env = self._get_env(tmp_path)
        self._deploy(env, tmp_path)
        assert env.contains_executable(self.get_contained_executable())

    def test_envspec_str(self):
        print("env spec", str(self.get_env_spec()))

    def test_default_settings(self):
        settings_cls = self.get_settings_cls()
        if settings_cls is None:
            pytest.skip("No settings class defined.")
        settings_cls()

    def test_shellcmd(self, tmp_path):
        env = self._get_env(tmp_path)

        if env.is_deployable():
            pytest.skip("Environment is deployable, using test_deploy instead.")

        self._deploy_within(env, tmp_path)
        cmd = self.get_test_cmd()
        decorated_cmd = env.managed_decorate_shellcmd(cmd)
        assert cmd != decorated_cmd
        assert env.run_cmd(decorated_cmd).returncode == 0

    async def _cache_assets(self, env):
        for asset in await env.get_cache_assets():
            await env.managed_cache_asset(asset)

    def test_deploy(self, tmp_path):
        env = self._get_env(tmp_path)
        self._deploy(env, tmp_path)
        cmd = env.managed_decorate_shellcmd(self.get_test_cmd())
        assert self.shell_executable.run(cmd).returncode == 0

    def test_cache(self, tmp_path):
        env = self._get_env(tmp_path)
        if not env.is_cacheable():
            pytest.skip("Environment either not deployable or not cacheable.")

        assert isinstance(env, CacheableEnvBase)

        self._deploy_within(env, tmp_path)
        asyncio.run(self._cache_assets(env))

        assert any(env.cache_path.iterdir())

    def test_pin(self, tmp_path):
        env = self._get_env(tmp_path)
        if not env.is_pinnable():
            pytest.skip("Environment is not pinnable.")

        assert isinstance(env, PinnableEnvBase)

        self._deploy_within(env, tmp_path)
        asyncio.run(env.pin())
        assert env.pinfile.exists()
        print("Pinfile content:", env.pinfile.read_text(), sep="\n")

    def test_report_software(self, tmp_path):
        env = self._get_env(tmp_path)
        rep = env.report_software()
        assert all(isinstance(s, SoftwareReport) for s in rep)

    def test_identity_attributes(self):
        spec = self.get_env_spec()
        assert all(
            isinstance(attr, str) and hasattr(spec, attr)
            for attr in spec.identity_attributes()
        )

    def test_source_path_attributes(self):
        spec = self.get_env_spec()

        def is_source_file_or_none(attr: str) -> bool:
            val = getattr(spec, attr)
            return val is None or isinstance(val, EnvSpecSourceFile)

        assert all(
            isinstance(attr, str)
            and hasattr(spec, attr)
            and is_source_file_or_none(attr)
            for attr in spec.source_path_attributes()
        ), "bug in plugin: all source path attributes must be of type EnvSpecSourceFile"

    def _get_cached_env_spec(self):
        spec = deepcopy(self.get_env_spec())
        for attr in spec.source_path_attributes():
            source_file = getattr(spec, attr)
            if source_file is not None:
                if source_file.suffix_replacement is not None:
                    source_file.path_or_uri = _replace_suffix(
                        source_file.path_or_uri,
                        source_file.suffix_replacement.old_suffixes,
                        source_file.suffix_replacement.new_suffix,
                    )
                    source_file.suffix_replacement = None
                source_file.cached = Path(source_file.path_or_uri)
        return spec

    def setup_workspace(self, tmp_path) -> None:
        """
        Setup a workspace for testing. This method can be overridden by subclasses
        to provide additional setup steps.
        """
        pass

    def get_envvars(self) -> Set[str]:
        """Return set of environment variables to be passed to the environment."""
        return set()

    def _get_env(self, tmp_path) -> EnvBase:
        self.setup_workspace(tmp_path)

        env_cls = self.get_env_cls()
        spec = self._get_cached_env_spec()
        settings = self.get_settings()

        within_cls = self.get_within_cls()
        if within_cls is not None:
            within_spec = self.get_within_spec()
            assert within_spec is not None, (
                "error: if get_within_cls returns not None, get_within_spec may not return None"
            )
            within = self._get_env_by_cls(
                within_cls,
                within_spec,
                self.get_within_settings(),
                tmp_path,
                mountpoints=[self.get_provider_prefix(spec, tmp_path)],
            )
        else:
            within = None

        return self._get_env_by_cls(env_cls, spec, settings, tmp_path, within=within)

    def get_provider_prefix(self, spec: EnvSpecBase, tmp_path) -> Path:
        provider = spec.module().__name__
        return tmp_path / provider

    def _get_env_by_cls(
        self,
        env_cls: Type[EnvBase],
        spec: EnvSpecBase,
        settings: Optional[SoftwareDeploymentSettingsBase],
        tmp_path,
        mountpoints: List[Path] = [],
        within: Optional[EnvBase] = None,
    ) -> EnvBase:
        # tempdir should not be env provider specific but global
        tempdir = tmp_path / "temp"

        # everything below is env provider specific
        provider_prefix = self.get_provider_prefix(spec, tmp_path)
        deployment_prefix = provider_prefix / "deployments"
        cache_prefix = provider_prefix / "cache"
        pinfile_prefix = provider_prefix / "pinfiles"

        tempdir.mkdir(parents=True, exist_ok=True)
        deployment_prefix.mkdir(parents=True, exist_ok=True)
        cache_prefix.mkdir(parents=True, exist_ok=True)
        pinfile_prefix.mkdir(parents=True, exist_ok=True)

        return env_cls(
            spec=spec,
            settings=settings,
            shell_executable=self.shell_executable,
            tempdir=tempdir,
            mountpoints=[Path(os.getcwd())] + mountpoints,
            envvars=self.get_envvars(),
            deployment_prefix=deployment_prefix,
            cache_prefix=cache_prefix,
            pinfile_prefix=pinfile_prefix,
            within=within,
        )

    def _deploy_within(self, env: EnvBase, tmp_path):
        if env.within is not None and env.within.is_deployable():
            self._deploy(env.within, tmp_path)

    def _deploy(self, env: EnvBase, tmp_path):
        if not env.is_deployable():
            pytest.skip("Environment is not deployable.")

        self._deploy_within(env, tmp_path)

        if env.is_pinnable():
            assert isinstance(env, PinnableEnvBase)
            asyncio.run(env.pin())
        if env.is_cacheable():
            asyncio.run(self._cache_assets(env))

        assert isinstance(env, DeployableEnvBase)
        asyncio.run(env.deploy())
        assert any((tmp_path / env.spec.module().__name__ / "deployments").iterdir())


def _replace_suffix(path: Union[Path, str], suffix: List[str], replacement: str) -> str:
    path = str(path)
    for suff in suffix:
        if path.endswith(suff):
            return path[: -len(suff)] + replacement
    raise ValueError(f"Path {path} does not end with any of the suffixes {suffix}")
