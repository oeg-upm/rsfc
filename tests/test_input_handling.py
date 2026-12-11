"""
Input handling beyond the CLI:

* Repository URLs (GitHub/GitLab detection, API URL, .git suffix, w3id)
* Identifiers (DOIs in their different forms)
* SOMEF metadata file (--metadata)
* Test identifier (--id)
* Local / remote mode in ExecutionContext

All HTTP requests are mocked.
"""

import json
from unittest.mock import patch

import pytest
import requests

from rsfc.harvesters import github_harvester as gh
from rsfc.model.executionContext import ExecutionContext
from rsfc.model.rsfcEvaluator import RSFCEvaluator
from rsfc.utils import constants, rsfc_helpers


# --------------------------------------------------------------------------- #
# Repository URL
# --------------------------------------------------------------------------- #
class TestDetectRepoType:

    @pytest.mark.parametrize("url", [
        "https://github.com/owner/repo",
        "http://github.com/owner/repo",
        "https://GitHub.com/Owner/Repo",
    ])
    def test_github(self, url):
        assert gh.detect_repo_type(url) == "GITHUB"

    @pytest.mark.parametrize("url", [
        "https://gitlab.com/group/repo",
        "https://gitlab.example.org/group/sub/repo",
    ])
    def test_gitlab_by_hostname(self, url):
        # If the host contains "gitlab" there is no need to query the API
        with patch.object(gh.requests, "get") as get:
            assert gh.detect_repo_type(url) == "GITLAB"
            get.assert_not_called()

    @pytest.mark.parametrize("status", [200, 401])
    def test_gitlab_self_hosted(self, status, response_factory):
        with patch.object(gh.requests, "get", return_value=response_factory(status)) as get:
            assert gh.detect_repo_type("https://code.myuni.org/g/r") == "GITLAB"
        get.assert_called_once_with("https://code.myuni.org/api/v4/version", timeout=10)

    @pytest.mark.parametrize("status", [404, 500])
    def test_unknown_host_is_rejected(self, status, response_factory):
        with patch.object(gh.requests, "get", return_value=response_factory(status)):
            with pytest.raises(ValueError, match="Unsupported"):
                gh.detect_repo_type("https://bitbucket.org/o/r")
                
    def test_unsupported_forge_error_type(self, response_factory):
        from rsfc.utils.exceptions import RSFCError, UnsupportedRepositoryError
        with patch.object(gh.requests, "get", return_value=response_factory(404)):
            with pytest.raises(UnsupportedRepositoryError, match="bitbucket.org") as exc_info:
                gh.detect_repo_type("https://bitbucket.org/o/r")
        # Caught by main as an RSFCError, and still a ValueError for older handlers
        assert isinstance(exc_info.value, RSFCError)
        assert isinstance(exc_info.value, ValueError)

    def test_unreachable_host(self):
        with patch.object(gh.requests, "get", side_effect=requests.ConnectionError):
            with pytest.raises(ValueError):
                gh.detect_repo_type("https://does-not-exist.invalid/o/r")

    def test_string_that_is_not_a_url(self):
        with patch.object(gh.requests, "get", side_effect=requests.ConnectionError):
            with pytest.raises(ValueError):
                gh.detect_repo_type("this is not a url")


class TestRepoApiUrl:
    """``get_repo_api_url`` without going through __init__ (which makes requests)."""

    @staticmethod
    def _harvester(url, repo_type):
        h = object.__new__(gh.GithubHarvester)
        h.repo_url = url
        h.repo_type = repo_type
        return h

    def test_github(self):
        h = self._harvester("https://github.com/oeg-upm/rsfc", "GITHUB")
        assert h.get_repo_api_url() == "https://api.github.com/repos/oeg-upm/rsfc"

    def test_github_with_trailing_slash(self):
        h = self._harvester("https://github.com/oeg-upm/rsfc/", "GITHUB")
        assert h.get_repo_api_url() == "https://api.github.com/repos/oeg-upm/rsfc"

    def test_gitlab_with_subgroups_and_git_suffix(self):
        h = self._harvester("https://gitlab.com/group/sub/project.git", "GITLAB")
        assert h.get_repo_api_url() == (
            "https://gitlab.com/api/v4/projects/group%2Fsub%2Fproject"
        )

    @pytest.mark.parametrize("url", ["https://github.com/owner-only", "https://github.com/"])
    def test_path_too_short(self, url):
        with pytest.raises(ValueError, match="parsing repository API URL"):
            self._harvester(url, "GITHUB").get_repo_api_url()

    def test_unsupported_type(self):
        with pytest.raises(ValueError, match="not within supported types"):
            self._harvester("https://x.org/a/b", "BITBUCKET").get_repo_api_url()


class TestUrlHelpers:

    @pytest.mark.parametrize("url,expected", [
        ("https://github.com/o/r.git", "https://github.com/o/r"),
        ("https://github.com/o/r", "https://github.com/o/r"),
        ("https://github.com/o/r.github", "https://github.com/o/r.github"),
        (None, None),
        ("", ""),
    ])
    def test_remove_git_from_url(self, url, expected):
        assert rsfc_helpers.remove_git_from_url(url) == expected
        
    @pytest.mark.parametrize("value,expected", [
        ("10.5281/zenodo.123", True),
        ("https://doi.org/10.5281/zenodo.123", True),
        ("https://zenodo.org/records/123", True),
        ("https://zenodo.org/record/123", True),
        ("DOI: 10.5281/ZENODO.123", True),
        ("https://github.com/o/r", False),
        ("https://doi.org/10.1000/xyz", False),     # DOI, but not from Zenodo
        ("https://zenodo.org/communities/abc", False),
        ("", False),
        (None, False),
    ])
    def test_is_zenodo_url(self, value, expected):
        assert rsfc_helpers.is_zenodo_url(value) is expected

    @pytest.mark.parametrize("url,expected", [
        ("https://github.com/o/r", True),
        ("http://gitlab.com/g/sub/p", True),
        ("https://github.com/o/r/", True),
        ("https://github.com/o", False),
        ("github.com/o/r", False),
        ("ftp://github.com/o/r", False),
        ("not a url", False),
        ("", False),
        (None, False),
    ])
    def test_is_valid_repo_url(self, url, expected):
        assert rsfc_helpers.is_valid_repo_url(url) is expected

    def test_resolve_w3id_ignores_regular_urls(self):
        with patch.object(rsfc_helpers.requests, "get") as get:
            assert rsfc_helpers.resolve_w3id("https://github.com/o/r") == "https://github.com/o/r"
            get.assert_not_called()

    def test_resolve_w3id_follows_redirect(self, response_factory):
        resp = response_factory(200, url="https://github.com/o/r")
        with patch.object(rsfc_helpers.requests, "get", return_value=resp) as get:
            assert rsfc_helpers.resolve_w3id("https://w3id.org/x") == "https://github.com/o/r"
        get.assert_called_once_with("https://w3id.org/x", allow_redirects=True, timeout=10)

    def test_resolve_w3id_network_error_returns_none(self):
        with patch.object(rsfc_helpers.requests, "get", side_effect=requests.Timeout):
            assert rsfc_helpers.resolve_w3id("https://w3id.org/x") is None


# --------------------------------------------------------------------------- #
# Identifiers (DOIs, URLs...)
# --------------------------------------------------------------------------- #
class TestNormalizeIdentifier:

    @pytest.mark.parametrize("raw,expected", [
        ("10.5281/zenodo.123456", "https://doi.org/10.5281/zenodo.123456"),
        ("doi:10.5281/zenodo.1", "https://doi.org/10.5281/zenodo.1"),
        ("DOI: 10.5281/zenodo.1", "https://doi.org/10.5281/zenodo.1"),
        ("https://doi.org/10.1/abc", "https://doi.org/10.1/abc"),
        ("  https://doi.org/10.1/abc  ", "https://doi.org/10.1/abc"),
        (["", "10.1234/x"], "https://doi.org/10.1234/x"),
        ({"value": "10.1234/x"}, "https://doi.org/10.1234/x"),
        ("not-an-id", "not-an-id"),
    ])
    def test_without_network(self, raw, expected):
        with patch.object(rsfc_helpers.requests, "head") as head:
            assert rsfc_helpers.normalize_identifier_url(raw) == expected
            head.assert_not_called()

    def test_generic_url_follows_redirects(self, response_factory):
        resp = response_factory(200, url="https://zenodo.org/records/1")
        with patch.object(rsfc_helpers.requests, "head", return_value=resp):
            assert (
                rsfc_helpers.normalize_identifier_url("https://bit.ly/abc")
                == "https://zenodo.org/records/1"
            )

    def test_generic_url_with_error_returns_original(self):
        with patch.object(rsfc_helpers.requests, "head", side_effect=requests.ConnectionError):
            assert rsfc_helpers.normalize_identifier_url("https://x.org/a") == "https://x.org/a"


# --------------------------------------------------------------------------- #
# --metadata file and execution mode
# --------------------------------------------------------------------------- #
SOMEF_MIN = {
    "name": [{"result": {"value": "my-software"}}],
    "version": [{"result": {"tag": "v1.2.3", "value": "1.2.3"}}],
}


@pytest.fixture
def no_harvesters():
    """Prevent ExecutionContext from running SOMEF or the GitHub harvester."""
    with patch("rsfc.model.executionContext.som.SomefHarvester") as somef, \
         patch("rsfc.model.executionContext.gt.GithubHarvester") as ghh:
        somef.return_value.somef_data = SOMEF_MIN
        yield somef, ghh


class TestMetadataFile:

    def test_valid_json(self, tmp_path, no_harvesters):
        md = tmp_path / "somef.json"
        md.write_text(json.dumps(SOMEF_MIN))
        somef, _ = no_harvesters
        ctx = ExecutionContext("https://github.com/o/r", None, None, str(md), None, False, "remote")
        somef.assert_not_called()  # with --metadata, SOMEF is not run
        assert ctx.somef_data == SOMEF_MIN
        assert (ctx.sw_name, ctx.sw_version) == ("my-software", "v1.2.3")

    def test_corrupt_json_returns_empty_dict(self, tmp_path, no_harvesters, capsys):
        md = tmp_path / "broken.json"
        md.write_text("{this is not json")
        ctx = ExecutionContext("https://github.com/o/r", None, None, str(md), None, False, "remote")
        assert ctx.somef_data == {}
        assert not ctx.sw_name and not ctx.sw_version
        assert "Error loading metadata file" in capsys.readouterr().out

    def test_missing_file(self, tmp_path, no_harvesters):
        ctx = ExecutionContext("https://github.com/o/r", None, None,
                               str(tmp_path / "nope.json"), None, False, "remote")
        assert ctx.somef_data == {}

    @pytest.mark.parametrize("somef_data,expected", [
        ({}, (None, None)),
        ({"name": [], "version": []}, ([], [])),  # current behaviour: empty lists
        ({"name": [{"result": {"value": "x"}}]}, ("x", [])),
        ({"version": [{"result": {"value": "0.1"}}]}, ([], "0.1")),
    ])
    def test_get_basic_metadata(self, somef_data, expected):
        ctx = object.__new__(ExecutionContext)
        name, version = ctx.get_basic_metadata(somef_data)
        # Normalise "empty" so the test is not coupled to [] vs None
        assert (name or None, version or None) == tuple(e or None for e in expected)


class TestExecutionMode:

    def test_remote_mode(self, no_harvesters):
        somef, ghh = no_harvesters
        ctx = ExecutionContext("https://github.com/o/r", "dev", None, None, "tok", False, "remote")
        ghh.assert_called_once_with("https://github.com/o/r", "dev", None, "tok")
        kwargs = somef.call_args.args[0]
        assert kwargs["repo_url"] == "https://github.com/o/r"
        assert kwargs["branch"] == "dev"
        assert "local_repo" not in kwargs
        assert ctx.get_context()["evaluated_tests"] == constants.REMOTE_EXEC_TESTS

    def test_remote_mode_with_tag(self, no_harvesters):
        somef, _ = no_harvesters
        ExecutionContext("https://github.com/o/r", None, "v1", None, None, False, "remote")
        kwargs = somef.call_args.args[0]
        assert kwargs["tag"] == "v1" and "branch" not in kwargs
        
    def test_remote_mode_with_doi(self, no_harvesters):
        somef, ghh = no_harvesters
        doi = "https://doi.org/10.5281/zenodo.123"
        ctx = ExecutionContext("https://github.com/o/r", None, "v1", None, None, False, "remote", doi)
        ghh.assert_called_once_with("https://github.com/o/r", None, "v1", None)
        kwargs = somef.call_args.args[0]
        # SOMEF refuses doi combined with repo_url, so only the DOI is passed
        assert kwargs["doi"] == doi and "repo_url" not in kwargs
        assert kwargs["tag"] == "v1"
        assert ctx.get_context()["sw_id"] == doi

    def test_without_doi_there_is_no_sw_id(self, no_harvesters):
        ctx = ExecutionContext("https://github.com/o/r", None, None, None, None, False, "remote")
        assert "doi" not in no_harvesters[0].call_args.args[0]
        assert ctx.get_context()["sw_id"] is None

    def test_local_mode(self, no_harvesters, tmp_path):
        somef, ghh = no_harvesters
        ctx = ExecutionContext(str(tmp_path), None, None, None, None, False, "local")
        ghh.assert_not_called()
        assert somef.call_args.args[0]["local_repo"] == str(tmp_path)
        context = ctx.get_context()
        assert context["gh_data"] is None
        assert context["evaluated_tests"] == constants.LOCAL_EXEC_TESTS

    def test_local_tests_do_not_need_gh_data(self):
        """No test in LOCAL_EXEC_TESTS may depend on gh_data (which is None)."""
        from rsfc.utils.registry import test_registry
        import rsfc.rsfc_checks  # noqa: F401  (registers the checks)
        for tid in constants.LOCAL_EXEC_TESTS:
            info = test_registry.get_test(tid)
            if info is not None:  # unregistered ones are covered by the test below
                assert "gh_data" not in info["args"], tid

    def test_all_local_tests_are_registered(self):
        from rsfc.utils.registry import test_registry
        import rsfc.rsfc_checks  # noqa: F401
        missing = [t for t in constants.LOCAL_EXEC_TESTS if test_registry.get_test(t) is None]
        assert missing == []

    def test_all_remote_tests_are_registered(self):
        from rsfc.utils.registry import test_registry
        import rsfc.rsfc_checks  # noqa: F401
        missing = [t for t in constants.REMOTE_EXEC_TESTS if test_registry.get_test(t) is None]
        assert missing == []


# --------------------------------------------------------------------------- #
# --id: test identifier
# --------------------------------------------------------------------------- #
class TestTestIdInput:

    def _context(self, **extra):
        ctx = {
            "evaluated_tests": ["RSFC-08-1"],
            "somef_data": {},
            "gh_data": None,
            "repo_url": "https://github.com/o/r",
        }
        ctx.update(extra)
        return ctx

    def test_valid_id_runs_only_that_test(self):
        ev = RSFCEvaluator(self._context())
        ev.assess_indicators("RSFC-08-2")
        assert [r["test_id"] for r in ev.get_results()] == ["RSFC-08-2"]

    def test_no_id_runs_the_mode_list(self):
        ev = RSFCEvaluator(self._context(evaluated_tests=["RSFC-08-1", "RSFC-08-2"]))
        ev.assess_indicators()
        assert [r["test_id"] for r in ev.get_results()] == ["RSFC-08-1", "RSFC-08-2"]

    def test_unknown_id_is_warned_and_skipped(self, capsys):
        ev = RSFCEvaluator(self._context())
        ev.assess_indicators("RSFC-99-9")
        assert ev.get_results() == []
        assert "is not registered" in capsys.readouterr().out

    def test_context_missing_required_data(self, capsys):
        ctx = self._context()
        del ctx["somef_data"]
        ev = RSFCEvaluator(ctx)
        ev.assess_indicators("RSFC-08-1")
        assert ev.get_results() == []
        assert "does not include necessary data 'somef_data'" in capsys.readouterr().out

    def test_badge_without_checks_returns_none(self):
        assert rsfc_helpers.generate_badge([]) is None

    @pytest.mark.parametrize("passed,total,score,color", [
        (10, 10, 100, "brightgreen"),
        (9, 10, 90, "brightgreen"),
        (7, 10, 70, "green"),
        (5, 10, 50, "yellow"),
        (4, 10, 40, "red"),
        (0, 3, 0, "red"),
    ])
    def test_badge_score_and_color(self, passed, total, score, color):
        checks = [{"output": "true"}] * passed + [{"output": "false"}] * (total - passed)
        assert f"coverage_{score}%25-{color}" in rsfc_helpers.generate_badge(checks)

    def test_rate_limit_inside_a_check_is_propagated(self, monkeypatch):
        from rsfc.utils.exceptions import GithubRateLimitExceeded
        from rsfc.utils.registry import test_registry

        def boom(somef_data):
            raise Exception("Token lacks required permissions or scopes")

        monkeypatch.setitem(test_registry._registry, "RSFC-BOOM",
                            {"func": boom, "args": ["somef_data"]})
        with pytest.raises(GithubRateLimitExceeded):
            RSFCEvaluator(self._context()).assess_indicators("RSFC-BOOM")

    def test_error_in_one_check_does_not_silence_the_rest(self, monkeypatch, capsys):
        from rsfc.utils.registry import test_registry

        def boom(somef_data):
            raise KeyError("unexpected SOMEF data")

        monkeypatch.setitem(test_registry._registry, "RSFC-BOOM",
                            {"func": boom, "args": ["somef_data"]})
        ev = RSFCEvaluator(self._context(evaluated_tests=["RSFC-08-1", "RSFC-BOOM", "RSFC-08-2"]))
        ev.assess_indicators()
        assert [r["test_id"] for r in ev.get_results()] == ["RSFC-08-1", "RSFC-08-2"]
        out = capsys.readouterr().out
        assert "Error at test RSFC-BOOM: KeyError" in out
        assert "unexpected SOMEF data" in out

    @pytest.mark.parametrize("exc_class", ["GithubRateLimitExceeded", "RepositoryNotFoundError"])
    def test_rsfc_errors_inside_a_check_stop_the_assessment(self, monkeypatch, exc_class):
        from rsfc.utils import exceptions
        from rsfc.utils.registry import test_registry
        exc = getattr(exceptions, exc_class)

        def boom(somef_data):
            raise exc("stop everything")

        monkeypatch.setitem(test_registry._registry, "RSFC-BOOM",
                            {"func": boom, "args": ["somef_data"]})
        ev = RSFCEvaluator(self._context(evaluated_tests=["RSFC-BOOM", "RSFC-08-1"]))
        with pytest.raises(exc, match="stop everything"):
            ev.assess_indicators()
        assert ev.get_results() == []  # the following checks are not run

    
    def test_remote_id_in_local_mode_warns(self, capsys):
        ev = RSFCEvaluator(self._context(gh_data=None))
        ev.assess_indicators("RSFC-04-5")
        assert "RSFC-04-5" in capsys.readouterr().out