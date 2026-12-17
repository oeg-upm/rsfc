"""
Shared pytest configuration for RSFC.

What this file does:
  1. Adds ``src/`` to the path so ``import rsfc`` works without installing the package.
  2. If SOMEF is not installed, injects a fake module so imports do not fail
     (unit tests must NEVER run the real SOMEF).
  3. Blocks any real HTTP request: if a test forgets to mock something,
     it fails with a clear error instead of reaching the internet.
  4. Provides reusable fixtures: fake HTTP responses, fake ``gh_data``,
     sample ``somef_data``, etc.

NOTE: call checks through their module (``from rsfc.rsfc_checks import frsm_01``
and then ``frsm_01.id_presence_and_resolves(...)``), so that ``requests`` can be
patched on that same module.
"""

import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests

# --------------------------------------------------------------------------- #
# 1. src/ on the path
# --------------------------------------------------------------------------- #
SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

# --------------------------------------------------------------------------- #
# 2. Fake SOMEF if it is not installed
# --------------------------------------------------------------------------- #
try:  # pragma: no cover - depends on the environment
    import somef_core.somef_cli  # noqa: F401
except ImportError:  # pragma: no cover
    _somef = types.ModuleType("somef_core")
    _somef_cli = types.ModuleType("somef_core.somef_cli")

    def _fake_run_cli(**kwargs):
        raise RuntimeError("SOMEF is not available in tests: mock it.")

    _somef_cli.run_cli = _fake_run_cli
    _somef.somef_cli = _somef_cli
    sys.modules["somef_core"] = _somef
    sys.modules["somef_core.somef_cli"] = _somef_cli


# --------------------------------------------------------------------------- #
# 3. No network in tests
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    """Any real request (requests.get/head/Session...) raises an error."""

    def _blocked(self, method, url, *args, **kwargs):
        raise RuntimeError(
            f"Real HTTP request blocked in tests: {method} {url}. "
            "Mock the call."
        )

    monkeypatch.setattr(requests.sessions.Session, "request", _blocked)


@pytest.fixture(autouse=True)
def isolated_cwd(tmp_path, monkeypatch):
    """RSFC writes to ./rsfc_output and ./RSFC_REPORT.md: make it do so in a tmp dir."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


# --------------------------------------------------------------------------- #
# 4. Reusable fixtures
# --------------------------------------------------------------------------- #
def make_response(status_code=200, json_data=None, text="", headers=None, url=None):
    """Build an object that behaves like ``requests.Response``."""
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.text = text
    resp.url = url
    resp.json.return_value = json_data if json_data is not None else {}

    def _raise_for_status():
        if status_code >= 400:
            raise requests.HTTPError(f"{status_code} Error", response=resp)

    resp.raise_for_status.side_effect = _raise_for_status
    return resp


@pytest.fixture
def response_factory():
    """Fixture that returns the ``make_response`` function."""
    return make_response


@pytest.fixture
def fake_gh_data():
    """
    Stand-in for ``GithubHarvester`` with the attributes the checks use.
    Each test can override whatever it needs.
    """
    return SimpleNamespace(
        repo_url="https://github.com/owner/repo",
        repo_type="GITHUB",
        cff=None,
        codemeta=None,
        commits=("https://api.github.com/repos/owner/repo/commits?...", []),
        issues=[],
        bug_issues=[],
        tests=[],
        version=None,
    )


@pytest.fixture
def somef_identifier():
    """Build an ``identifier`` entry in SOMEF's format."""

    def _build(value, source="https://raw.githubusercontent.com/o/r/main/README.md"):
        return {"result": {"value": value, "type": "Url"}, "source": source}

    return _build


@pytest.fixture
def check_assert():
    """Assert that a dict returned by a check has the expected structure."""

    def _assert(result, test_id, output):
        assert result["@type"] == "CheckResult"
        assert result["test_id"] == test_id
        assert result["output"] == output, result["evidence"]
        assert "evidence" in result and "suggestions" in result

    return _assert