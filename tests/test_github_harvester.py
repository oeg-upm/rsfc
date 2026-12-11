"""
Requests to the GitHub / GitLab APIs (rsfc.harvesters.github_harvester).

``requests.Session.request`` is mocked with a "router" that returns a different
response depending on the URL, so a full GithubHarvester can be built without
network access and we can check which endpoints are called, with which headers,
and what is done with the response (rate limit, 404, unexpected data...).
"""

import pytest
import requests

from rsfc.harvesters import github_harvester as gh
from rsfc.utils.exceptions import GithubRateLimitExceeded, RepositoryNotFoundError
from tests.conftest import make_response

GH_API = "https://api.github.com/repos/owner/repo"
GL_API = "https://gitlab.com/api/v4/projects/group%2Frepo"


class FakeAPI:
    """
    URL -> response router, installed as ``Session.request``.
    Routes are matched with "contains", and the first registered rule wins.
    Every call is recorded so it can be inspected afterwards.
    """

    def __init__(self):
        self.routes = []
        self.calls = []

    def add(self, fragment, response):
        self.routes.append((fragment, response))
        return self

    def __call__(self, session, method, url, **kwargs):
        self.calls.append({"method": method, "url": url,
                           "headers": {**session.headers, **(kwargs.get("headers") or {})},
                           "params": kwargs.get("params")})
        for fragment, response in self.routes:
            if fragment in url:
                if isinstance(response, Exception):
                    raise response
                return response
        return make_response(404)

    def urls(self):
        return [c["url"] for c in self.calls]


def github_api_ok():
    """Typical responses from a healthy GitHub repository."""
    api = FakeAPI()
    api.add("/releases", make_response(200, json_data=[
        {"tag_name": "v1.0.0", "published_at": "2024-01-01T00:00:00Z"},
        {"tag_name": "v2.0.0", "published_at": "2025-06-01T00:00:00Z"},
        {"tag_name": "v1.5.0", "published_at": "2024-12-01T00:00:00Z"},
    ]))
    api.add("/contents/CITATION.cff", make_response(200, text="cff-version: 1.2.0\ntitle: repo\n"))
    api.add("/contents/codemeta.json", make_response(200, json_data={"name": "repo"}))
    api.add("/commits", make_response(200, json_data=[{"sha": "abc1234", "commit": {"message": "fixes #1"}}]))
    api.add("labels=bug", make_response(200, json_data=[
        {"number": 5, "title": "bug"},
        {"number": 6, "title": "PR", "pull_request": {}},
    ]))
    api.add("/issues", make_response(200, json_data=[
        {"number": 1, "title": "issue"},
        {"number": 2, "title": "PR", "pull_request": {}},
    ]))
    api.add("/git/trees/", make_response(200, json_data={"tree": [{"path": "tests/test_a.py"}]}))
    api.add(GH_API, make_response(200, json_data={"default_branch": "develop"}))
    return api


@pytest.fixture
def use_api(monkeypatch):
    def _install(api):
        # Wrap it in a function so it is bound as a method (receives the session)
        def _request(session, method, url, **kwargs):
            return api(session, method, url, **kwargs)
        monkeypatch.setattr(requests.sessions.Session, "request", _request)
        return api
    return _install


# --------------------------------------------------------------------------- #
# Full construction with every request mocked
# --------------------------------------------------------------------------- #
class TestFullHarvestGithub:

    def test_collects_everything(self, use_api):
        api = use_api(github_api_ok())
        h = gh.GithubHarvester("https://github.com/owner/repo", None, None, "tok")

        assert h.api_url == GH_API
        assert h.repo_branch == "develop"          # taken from the API
        assert h.version == "v2.0.0"               # most recent release by date
        assert h.cff["title"] == "repo"
        assert h.codemeta == {"name": "repo"}
        assert h.commits[1][0]["sha"] == "abc1234"
        assert [i["number"] for i in h.issues] == [1]      # PRs are filtered out
        assert [b["number"] for b in h.bug_issues] == [5]  # PRs are filtered out
        assert h.tests == [{"path": "tests/test_a.py"}]

        # Every call carries the token
        assert all(c["headers"]["Authorization"] == "token tok" for c in api.calls)

    def test_explicit_branch_overrides_default(self, use_api):
        api = use_api(github_api_ok())
        h = gh.GithubHarvester("https://github.com/owner/repo", "feature-x", None, None)
        assert h.repo_branch == "feature-x"
        assert GH_API in api.urls()  # repo info is still requested, to validate that it exists
        assert any("sha=feature-x" in u for u in api.urls())
        assert any("/git/trees/feature-x" in u for u in api.urls())

    def test_tag_is_used_as_ref(self, use_api):
        api = use_api(github_api_ok())
        h = gh.GithubHarvester("https://github.com/owner/repo", None, "v1.0.0", None)
        assert h.repo_branch == "v1.0.0"
        cff_call = next(c for c in api.calls if "CITATION.cff" in c["url"])
        assert cff_call["params"] == {"ref": "v1.0.0"}

    def test_no_token_sends_no_authorization(self, use_api):
        api = use_api(github_api_ok())
        gh.GithubHarvester("https://github.com/owner/repo", "main", None, None)
        assert all("Authorization" not in c["headers"] for c in api.calls)

    def test_no_cff_nor_codemeta(self, use_api):
        api = FakeAPI()
        api.add("CITATION.cff", make_response(404))
        api.add("codemeta.json", make_response(404))
        for frag, resp in github_api_ok().routes:
            api.add(frag, resp)
        use_api(api)
        h = gh.GithubHarvester("https://github.com/owner/repo", "main", None, None)
        assert h.cff is None
        assert h.codemeta is None


class TestRepositoryNotFound:
    """Missing / inaccessible repo -> RepositoryNotFoundError with a clear message."""

    @pytest.mark.parametrize("branch", [None, "main"], ids=["no_branch", "with_branch"])
    @pytest.mark.parametrize("status", [401, 404])
    def test_github(self, use_api, status, branch):
        api = use_api(FakeAPI().add(GH_API, make_response(status)))
        with pytest.raises(RepositoryNotFoundError, match=f"not found \\(HTTP {status}\\)"):
            gh.GithubHarvester("https://github.com/owner/repo", branch, None, None)
        assert api.urls() == [GH_API]  # stops at the very first request

    def test_github_403_without_rate_limit(self, use_api):
        use_api(FakeAPI().add(GH_API, make_response(403, headers={"X-RateLimit-Remaining": "10"})))
        with pytest.raises(RepositoryNotFoundError):
            gh.GithubHarvester("https://github.com/owner/repo", None, None, None)

    def test_rate_limit_is_still_rate_limit(self, use_api):
        use_api(FakeAPI().add(GH_API, make_response(403, headers={"X-RateLimit-Remaining": "0"})))
        with pytest.raises(GithubRateLimitExceeded):
            gh.GithubHarvester("https://github.com/owner/repo", None, None, None)

    def test_gitlab(self, use_api):
        use_api(FakeAPI().add(GL_API, make_response(404)))
        with pytest.raises(RepositoryNotFoundError, match="-t"):
            gh.GithubHarvester("https://gitlab.com/group/repo", None, None, None)

    def test_connection_error(self, use_api):
        use_api(FakeAPI().add(GH_API, requests.ConnectionError("DNS")))
        with pytest.raises(RepositoryNotFoundError, match="Could not connect"):
            gh.GithubHarvester("https://github.com/owner/repo", None, None, None)

    def test_server_error_is_not_masked(self, use_api):
        """A 500 does not mean 'not found': the HTTPError is propagated."""
        use_api(FakeAPI().add(GH_API, make_response(500)))
        with pytest.raises(requests.HTTPError):
            gh.GithubHarvester("https://github.com/owner/repo", None, None, None)


class TestFullHarvestGitlab:

    def test_collects_everything(self, use_api):
        api = FakeAPI()
        api.add("/releases", make_response(200, json_data=[
            {"tag_name": "v0.1", "released_at": "2024-01-01T00:00:00Z"}]))
        api.add("/repository/files/CITATION.cff/raw", make_response(200, text="title: gl\n"))
        api.add("/repository/files/codemeta.json/raw", make_response(200, json_data={"name": "gl"}))
        api.add("/repository/commits", make_response(200, json_data=[{"id": "deadbeef"}]))
        api.add("labels=bug", make_response(200, json_data=[{"iid": 3}]))
        api.add("/issues", make_response(200, json_data=[{"iid": 1}]))
        api.add("/repository/tree", make_response(200, json_data=[{"path": "test/x.py", "type": "blob"}]))
        api.add(GL_API, make_response(200, json_data={"default_branch": "main"}))
        use_api(api)

        h = gh.GithubHarvester("https://gitlab.com/group/repo", None, None, "gltok")

        assert h.repo_type == "GITLAB"
        assert h.api_url == GL_API
        assert h.version == "v0.1"
        assert h.cff == {"title": "gl"}
        assert h.issues == [{"iid": 1}]
        assert h.tests == [{"path": "test/x.py"}]
        assert all(c["headers"]["PRIVATE-TOKEN"] == "gltok" for c in api.calls)


# --------------------------------------------------------------------------- #
# safe_request: rate limits and HTTP errors
# --------------------------------------------------------------------------- #
def _bare_harvester(repo_type):
    h = object.__new__(gh.GithubHarvester)
    h.repo_type = repo_type
    h.session = requests.Session()
    return h


class TestSafeRequest:

    def test_200_returns_the_response(self, use_api):
        resp = make_response(200, json_data={"ok": True})
        use_api(FakeAPI().add("x", resp))
        assert _bare_harvester("GITHUB").safe_request("GET", "https://x") is resp

    def test_github_rate_limit_with_reset(self, use_api):
        use_api(FakeAPI().add("x", make_response(
            403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1700000000"})))
        with pytest.raises(GithubRateLimitExceeded, match="Resets at"):
            _bare_harvester("GITHUB").safe_request("GET", "https://x")

    @pytest.mark.parametrize("status", [403, 429])
    def test_github_rate_limit_without_reset(self, use_api, status):
        use_api(FakeAPI().add("x", make_response(status, headers={"X-RateLimit-Remaining": "0"})))
        with pytest.raises(GithubRateLimitExceeded):
            _bare_harvester("GITHUB").safe_request("GET", "https://x")

    def test_github_403_that_is_not_rate_limit(self, use_api):
        """A permissions 403 (requests still remaining) is NOT a rate limit."""
        use_api(FakeAPI().add("x", make_response(403, headers={"X-RateLimit-Remaining": "42"})))
        with pytest.raises(requests.HTTPError):
            _bare_harvester("GITHUB").safe_request("GET", "https://x")

    @pytest.mark.parametrize("headers,match", [
        ({"Retry-After": "30"}, "Retry after 30"),
        ({"RateLimit-Reset": "1700000000"}, "Resets at"),
        ({}, "GitLab rate limit exceeded"),
    ])
    def test_gitlab_rate_limit(self, use_api, headers, match):
        use_api(FakeAPI().add("x", make_response(429, headers=headers)))
        with pytest.raises(GithubRateLimitExceeded, match=match):
            _bare_harvester("GITLAB").safe_request("GET", "https://x")

    @pytest.mark.parametrize("status", [401, 404, 500])
    def test_other_http_errors(self, use_api, status):
        use_api(FakeAPI().add("x", make_response(status)))
        with pytest.raises(requests.HTTPError):
            _bare_harvester("GITHUB").safe_request("GET", "https://x")


# --------------------------------------------------------------------------- #
# Individual methods with "unusual" responses
# --------------------------------------------------------------------------- #
@pytest.fixture
def github_h():
    h = _bare_harvester("GITHUB")
    h.api_url = GH_API
    h.repo_branch = "main"
    return h


class TestIndividualRequests:

    def test_version_ignores_invalid_dates_and_drafts(self, use_api, github_h):
        use_api(FakeAPI().add("/releases", make_response(200, json_data=[
            {"tag_name": "broken", "published_at": "not-a-date"},
            {"tag_name": "draft", "published_at": None},
            {"tag_name": "v1", "published_at": "2024-01-01T00:00:00Z"},
        ])))
        assert github_h.get_soft_version() == "v1"

    def test_version_without_releases(self, use_api, github_h):
        use_api(FakeAPI().add("/releases", make_response(200, json_data=[])))
        assert github_h.get_soft_version() is None

    def test_version_network_error_returns_none(self, use_api, github_h):
        use_api(FakeAPI().add("/releases", requests.ConnectionError("down")))
        assert github_h.get_soft_version() is None

    def test_malformed_cff(self, use_api, github_h):
        """Invalid YAML: yaml.YAMLError currently propagates (it is not a RequestException)."""
        import yaml
        use_api(FakeAPI().add("CITATION.cff", make_response(200, text="a: [unclosed")))
        with pytest.raises(yaml.YAMLError):
            github_h.get_cff_file()

    def test_codemeta_network_error(self, use_api, github_h):
        use_api(FakeAPI().add("codemeta.json", requests.Timeout()))
        assert github_h.get_codemeta_file() is None

    def test_codemeta_requests_raw_content(self, use_api, github_h):
        api = use_api(FakeAPI().add("codemeta.json", make_response(200, json_data={})))
        github_h.get_codemeta_file()
        assert api.calls[0]["headers"]["Accept"] == "application/vnd.github.v3.raw"
        assert api.calls[0]["params"] == {"ref": "main"}

    def test_commits_90_day_window(self, use_api, github_h):
        api = use_api(FakeAPI().add("/commits", make_response(200, json_data=[])))
        url, commits = github_h.get_commits()
        assert commits == []
        assert "since=" in api.calls[0]["url"] and "per_page=100" in api.calls[0]["url"]
        assert url == api.calls[0]["url"]

    def test_empty_tree(self, use_api, github_h):
        use_api(FakeAPI().add("/git/trees/", make_response(200, json_data={})))
        assert github_h.get_tests() == []