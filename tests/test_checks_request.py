"""
Checks that make their own HTTP requests (with ``requests.get/head``)
and checks that consume what the harvester returns (``gh_data``).

Everything is mocked: we verify that every possible response (200, 404, 5xx,
timeout, HTML that does or does not link back to the repo...) produces the
right output ("true" / "false" / "indeterminate").

Checks are called through their module (e.g. ``frsm_01.id_presence_and_resolves``)
so that ``requests`` can be patched on that same module.
"""

from unittest.mock import patch

import pytest
import requests

from rsfc.rsfc_checks import frsm_01, frsm_04, frsm_07, frsm_09, frsm_14, frsm_17

REPO = "https://github.com/owner/repo"
README = "https://raw.githubusercontent.com/owner/repo/main/README.md"
CFF = "https://raw.githubusercontent.com/owner/repo/main/CITATION.cff"


# --------------------------------------------------------------------------- #
# RSFC-01-1: there is an identifier in the README and it resolves
# --------------------------------------------------------------------------- #
class TestRSFC_01_1:

    def run(self, somef_data):
        return frsm_01.id_presence_and_resolves(somef_data)

    def test_identifier_that_resolves(self, somef_identifier, response_factory, check_assert):
        data = {"identifier": [somef_identifier("https://doi.org/10.5281/zenodo.1")]}
        with patch.object(frsm_01.requests, "get", return_value=response_factory(200)) as get:
            result = self.run(data)
        check_assert(result, "RSFC-01-1", "true")
        get.assert_called_once_with("https://doi.org/10.5281/zenodo.1",
                                    allow_redirects=True, timeout=10, stream=True)

    @pytest.mark.parametrize("status", [404, 410, 500])
    def test_identifier_that_does_not_resolve(self, somef_identifier, response_factory, check_assert, status):
        data = {"identifier": [somef_identifier("https://doi.org/10.1/broken")]}
        with patch.object(frsm_01.requests, "get", return_value=response_factory(status)):
            check_assert(self.run(data), "RSFC-01-1", "false")

    @pytest.mark.parametrize("exc", [requests.Timeout, requests.ConnectionError, requests.TooManyRedirects])
    def test_network_error_is_indeterminate(self, somef_identifier, check_assert, exc):
        data = {"identifier": [somef_identifier("https://doi.org/10.1/x")]}
        with patch.object(frsm_01.requests, "get", side_effect=exc):
            check_assert(self.run(data), "RSFC-01-1", "indeterminate")

    def test_non_http_identifier_makes_no_request(self, somef_identifier, check_assert):
        data = {"identifier": [somef_identifier("10.5281/zenodo.1")]}
        with patch.object(frsm_01.requests, "get") as get:
            check_assert(self.run(data), "RSFC-01-1", "false")
        get.assert_not_called()

    def test_identifier_outside_readme(self, somef_identifier, check_assert):
        data = {"identifier": [somef_identifier("https://doi.org/10.1/x", source="codemeta.json")]}
        with patch.object(frsm_01.requests, "get") as get:
            check_assert(self.run(data), "RSFC-01-1", "false")
        get.assert_not_called()

    @pytest.mark.parametrize("order", ["readme_first", "zenodo_first"])
    def test_readme_identifier_is_not_overwritten(self, somef_identifier, response_factory,
                                                  check_assert, order):
        """With a Zenodo input, SOMEF adds the record's DOI (source = Zenodo) to the
        identifiers. It must not overwrite the result of the README identifier."""
        readme = somef_identifier("https://doi.org/10.5281/zenodo.1")
        zenodo = somef_identifier("https://doi.org/10.5281/zenodo.2",
                                  source="https://zenodo.org/records/2")
        ids = [readme, zenodo] if order == "readme_first" else [zenodo, readme]
        with patch.object(frsm_01.requests, "get", return_value=response_factory(200)) as get:
            check_assert(self.run({"identifier": ids}), "RSFC-01-1", "true")
        get.assert_called_once_with("https://doi.org/10.5281/zenodo.1",
                                    allow_redirects=True, timeout=10, stream=True)

    def test_only_the_first_readme_identifier_is_evaluated(self, somef_identifier,
                                                         response_factory, check_assert):
        ids = [somef_identifier("https://doi.org/10.1/first"),
               somef_identifier("https://doi.org/10.1/second")]
        with patch.object(frsm_01.requests, "get", return_value=response_factory(404)) as get:
            check_assert(self.run({"identifier": ids}), "RSFC-01-1", "false")
        get.assert_called_once()

    def test_no_identifier(self, check_assert):
        check_assert(self.run({}), "RSFC-01-1", "false")

    @pytest.mark.parametrize("value", [[], None], ids=["empty_list", "none"])
    def test_empty_identifier(self, check_assert, value):
        check_assert(self.run({"identifier": value}), "RSFC-01-1", "false")


# --------------------------------------------------------------------------- #
# RSFC-07-2: the identifier resolves to a page that links back to the repo
# --------------------------------------------------------------------------- #
LANDING_OK = f'<html><body><a href="{REPO}/">Code</a></body></html>'
LANDING_META = f'<html><head><meta name="codeRepository" content="{REPO}"></head></html>'
LANDING_KO = '<html><body><a href="https://github.com/other/repo">other</a></body></html>'


class TestRSFC_07_2:

    def run(self, somef_data, repo_url=REPO):
        return frsm_07.identifier_resolves_to_software(somef_data, repo_url)

    @pytest.mark.parametrize("html", [LANDING_OK, LANDING_META], ids=["link", "meta"])
    def test_landing_links_to_repo(self, somef_identifier, response_factory, check_assert, html):
        data = {"identifier": [somef_identifier("10.5281/zenodo.1")]}
        with patch.object(frsm_07.requests, "get", return_value=response_factory(200, text=html)) as get:
            check_assert(self.run(data), "RSFC-07-2", "true")
        # a "bare" DOI is normalised to https://doi.org/... before requesting it
        assert get.call_args.args[0] == "https://doi.org/10.5281/zenodo.1"

    def test_landing_does_not_link(self, somef_identifier, response_factory, check_assert):
        data = {"identifier": [somef_identifier("https://doi.org/10.1/x")]}
        with patch.object(frsm_07.requests, "get", return_value=response_factory(200, text=LANDING_KO)):
            check_assert(self.run(data), "RSFC-07-2", "false")

    def test_comparison_ignores_case_and_trailing_slash(self, somef_identifier, response_factory, check_assert):
        data = {"identifier": [somef_identifier("https://doi.org/10.1/x")]}
        html = '<a href="https://GitHub.com/Owner/Repo/">x</a>'
        with patch.object(frsm_07.requests, "get", return_value=response_factory(200, text=html)):
            check_assert(self.run(data), "RSFC-07-2", "true")

    def test_network_error(self, somef_identifier, check_assert):
        data = {"identifier": [somef_identifier("https://doi.org/10.1/x")]}
        with patch.object(frsm_07.requests, "get", side_effect=requests.Timeout):
            check_assert(self.run(data), "RSFC-07-2", "false")

    def test_uses_citation_identifier_when_none_in_readme(self, response_factory, check_assert):
        data = {"citation": [{"source": CFF, "result": {"identifier": [{"value": "10.5281/cff"}]}}]}
        with patch.object(frsm_07.requests, "get", return_value=response_factory(200, text=LANDING_OK)) as get:
            check_assert(self.run(data), "RSFC-07-2", "true")
        assert get.call_args.args[0] == "https://doi.org/10.5281/cff"

    def test_no_identifier_makes_no_request(self, check_assert):
        with patch.object(frsm_07.requests, "get") as get:
            check_assert(self.run({}), "RSFC-07-2", "false")
        get.assert_not_called()


# --------------------------------------------------------------------------- #
# RSFC-09-1: the URL belongs to GitHub/GitLab and responds
# --------------------------------------------------------------------------- #
class TestRSFC_09_1:

    def run(self, url):
        return frsm_09.is_github_repository(url)

    @pytest.mark.parametrize("status,expected", [
        (200, "true"), (404, "false"), (500, "indeterminate"), (403, "indeterminate"),
    ])
    def test_responses(self, response_factory, check_assert, status, expected):
        with patch.object(frsm_09.requests, "head", return_value=response_factory(status)) as head:
            check_assert(self.run(REPO), "RSFC-09-1", expected)
        head.assert_called_once_with(REPO, allow_redirects=True, timeout=5)

    def test_unsupported_forge_makes_no_head_request(self, check_assert):
        with patch("rsfc.rsfc_checks.frsm_09.detect_repo_type", side_effect=ValueError), \
             patch.object(frsm_09.requests, "head") as head:
            check_assert(self.run("https://bitbucket.org/o/r"), "RSFC-09-1", "false")
        head.assert_not_called()

    @pytest.mark.parametrize("exc", [requests.Timeout, requests.ConnectionError, requests.TooManyRedirects])
    def test_network_error_is_indeterminate(self, check_assert, exc):
        with patch.object(frsm_09.requests, "head", side_effect=exc):
            result = self.run(REPO)
        check_assert(result, "RSFC-09-1", "indeterminate")
        assert result["evidence"] == "Could not connect to the repository URL"


# --------------------------------------------------------------------------- #
# Checks that depend on gh_data (what the harvester returned)
# --------------------------------------------------------------------------- #
class TestChecksWithGhData:

    # RSFC-04-1 / 04-5: metadata files
    @pytest.mark.parametrize("cff,codemeta,somef,expected", [
        (None, None, {}, "false"),
        ({"title": "x"}, None, {}, "true"),
        (None, {"name": "x"}, {}, "true"),
        (None, None, {"has_package_file": [{}]}, "true"),
    ])
    def test_metadata_exists(self, fake_gh_data, check_assert, cff, codemeta, somef, expected):
        fake_gh_data.cff, fake_gh_data.codemeta = cff, codemeta
        check_assert(frsm_04.metadata_exists(somef, fake_gh_data), "RSFC-04-1", expected)

    @pytest.mark.parametrize("codemeta,expected", [(None, "false"), ({}, "true"), ({"name": "x"}, "true")])
    def test_codemeta_exists(self, fake_gh_data, check_assert, codemeta, expected):
        fake_gh_data.codemeta = codemeta
        check_assert(frsm_04.codemeta_exists(fake_gh_data), "RSFC-04-5", expected)

    # RSFC-14-1: presence of tests
    @pytest.mark.parametrize("tree,expected", [
        ([], "indeterminate"),                                      # empty / unavailable tree
        ([{"path": "src/main.py"}], "false"),
        ([{"path": "tests/test_x.py"}], "true"),
        ([{"path": "src/Test/Foo.java"}], "true"),
        ([{"path": "docs/testing.md"}], "false"),                   # docs are ignored
    ])
    def test_presence_of_tests(self, fake_gh_data, check_assert, tree, expected):
        fake_gh_data.tests = tree
        check_assert(frsm_14.presence_of_tests(fake_gh_data), "RSFC-14-1", expected)

    # RSFC-17-2: commit history
    def test_commit_history(self, fake_gh_data, check_assert):
        fake_gh_data.commits = ("url", [{"sha": "a"}])
        check_assert(frsm_17.commit_history(fake_gh_data), "RSFC-17-2", "true")
        fake_gh_data.commits = ("url", [])
        check_assert(frsm_17.commit_history(fake_gh_data), "RSFC-17-2", "false")

    # RSFC-17-3: commits linked to issues
    @pytest.mark.parametrize("commits,issues,expected", [
        ([], [{"number": 1}], "false"),
        ([{"sha": "abc1234567", "commit": {"message": "x"}}], [], "false"),
        ([{"sha": "abc1234567", "commit": {"message": "fix #1"}}], [{"number": 1}], "true"),
        ([{"sha": "abc1234567", "commit": {"message": "fix #2"}}], [{"number": 1}], "false"),
        ([{"id": "abc1234567", "message": "closes #7"}], [{"iid": 7}], "true"),  # GitLab format
    ])
    def test_commits_linked_issues(self, fake_gh_data, check_assert, commits, issues, expected):
        fake_gh_data.commits = ("url", commits)
        fake_gh_data.issues = issues
        check_assert(frsm_17.commits_linked_issues(fake_gh_data), "RSFC-17-3", expected)

    @pytest.mark.parametrize("message,expected", [
        ("fixes #12", "false"),          # '#1' must not match inside '#12'
        ("see #100", "false"),
        ("fixes #1", "true"),
        ("fixes #1.", "true"),
        ("(#1) refactor", "true"),
        ("closes #1, #2", "true"),
        ("#1", "true"),
    ])
    def test_issue_number_matches_exactly(self, fake_gh_data, check_assert, message, expected):
        fake_gh_data.commits = ("url", [{"sha": "abc1234", "commit": {"message": message}}])
        fake_gh_data.issues = [{"number": 1}]
        check_assert(frsm_17.commits_linked_issues(fake_gh_data), "RSFC-17-3", expected)