"""
Copyright (C) 2026 Lightwell

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

         http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

import argparse

import pytest

from import_orchestrator.commands.args import add_reconciliation_arg, reconciliation_enabled


class TestReconciliationEnabled:
    """The LIGHTWELL_ENABLE_RECONCILIATION feature flag defaults off and is opt-in."""

    def test_defaults_off(self, monkeypatch):
        monkeypatch.delenv("LIGHTWELL_ENABLE_RECONCILIATION", raising=False)
        assert reconciliation_enabled() is False

    @pytest.mark.parametrize("value", ["true", "TRUE", "True", " true "])
    def test_enabled_for_true(self, monkeypatch, value):
        monkeypatch.setenv("LIGHTWELL_ENABLE_RECONCILIATION", value)
        assert reconciliation_enabled() is True

    @pytest.mark.parametrize("value", ["", "false", "0", "yes", "1"])
    def test_disabled_otherwise(self, monkeypatch, value):
        monkeypatch.setenv("LIGHTWELL_ENABLE_RECONCILIATION", value)
        assert reconciliation_enabled() is False


class TestAddReconciliationArg:
    """The env var supplies the default; the CLI flag overrides it either way.

    The default is resolved once, when the parser is built, so the env var is read
    here and then propagated via ``args.enable_reconciliation``.
    """

    @staticmethod
    def _parse(argv):
        parser = argparse.ArgumentParser()
        add_reconciliation_arg(parser)
        return parser.parse_args(argv)

    def test_default_off_without_env(self, monkeypatch):
        monkeypatch.delenv("LIGHTWELL_ENABLE_RECONCILIATION", raising=False)
        assert self._parse([]).enable_reconciliation is False

    def test_default_from_env(self, monkeypatch):
        monkeypatch.setenv("LIGHTWELL_ENABLE_RECONCILIATION", "true")
        assert self._parse([]).enable_reconciliation is True

    def test_cli_flag_enables(self, monkeypatch):
        monkeypatch.delenv("LIGHTWELL_ENABLE_RECONCILIATION", raising=False)
        assert self._parse(["--enable-reconciliation"]).enable_reconciliation is True

    def test_cli_flag_overrides_env_off(self, monkeypatch):
        monkeypatch.setenv("LIGHTWELL_ENABLE_RECONCILIATION", "true")
        assert self._parse(["--no-enable-reconciliation"]).enable_reconciliation is False
