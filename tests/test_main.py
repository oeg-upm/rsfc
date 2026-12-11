"""
Tests for the command-line interface (rsfc.main).

They check that the CLI tells valid and invalid option combinations apart
BEFORE launching the assessment. ``start_assessment`` is always mocked:
here we only care about what reaches (or does not reach) the core.
"""

import json
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from rsfc.main import main
from rsfc.utils import constants
from rsfc.utils.exceptions import GithubRateLimitExceeded, RepositoryNotFoundError, UnsupportedRepositoryError, ZenodoRecordError
from types import SimpleNamespace

REPO = "https://github.com/owner/repo"
FAKE_ASSESSMENT = {"checks": [{"test_id": "RSFC-01-1", "output": "true"}]}
FAKE_TABLE = "+---- table ----+"

# Every test that exists in remote mode but not in local mode
REMOTE_ONLY_TESTS = sorted(set(constants.REMOTE_EXEC_TESTS) - set(constants.LOCAL_EXEC_TESTS))

DOI_URL = "https://doi.org/10.5281/zenodo.123"


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def mock_assessment():
    """Mock the core so the CLI does nothing real."""
    with patch(
        "rsfc.rsfc_core.start_assessment",
        return_value=(FAKE_ASSESSMENT, FAKE_TABLE),
    ) as m:
        yield m


@pytest.fixture
def local_repo(tmp_path):
    d = tmp_path / "my_repo"
    d.mkdir()
    return str(d)


# --------------------------------------------------------------------------- #
# INVALID combinations: must fail with UsageError (exit code 2)
# and never reach start_assessment.
# --------------------------------------------------------------------------- #
class TestInvalidInputs:

    def test_neither_repo_nor_local(self, runner, mock_assessment):
        result = runner.invoke(main, [])
        assert result.exit_code == 2
        assert "Either '--repo' or '--local' must be passed" in result.output
        mock_assessment.assert_not_called()

    def test_repo_and_local_together(self, runner, mock_assessment, local_repo):
        result = runner.invoke(main, ["--repo", REPO, "--local", local_repo])
        assert result.exit_code == 2
        assert "at the same time" in result.output
        mock_assessment.assert_not_called()

    @pytest.mark.parametrize(
        "remote_opt",
        [["-b", "develop"], ["-v", "v1.0.0"], ["-t", "ghp_token"]],
        ids=["branch", "tag", "token"],
    )
    def test_remote_options_with_local(self, runner, mock_assessment, local_repo, remote_opt):
        result = runner.invoke(main, ["--local", local_repo, *remote_opt])
        assert result.exit_code == 2
        assert "cannot be used with '--local'" in result.output
        mock_assessment.assert_not_called()

    def test_branch_and_tag_together(self, runner, mock_assessment):
        result = runner.invoke(main, ["--repo", REPO, "-b", "main", "-v", "v1.0"])
        assert result.exit_code == 2
        assert "'-b' and '-v'" in result.output
        mock_assessment.assert_not_called()

    def test_local_path_does_not_exist(self, runner, mock_assessment, tmp_path):
        result = runner.invoke(main, ["--local", str(tmp_path / "does_not_exist")])
        assert result.exit_code == 2
        assert "does not exist" in result.output
        mock_assessment.assert_not_called()

    def test_local_is_a_file(self, runner, mock_assessment, tmp_path):
        f = tmp_path / "file.txt"
        f.write_text("hello")
        result = runner.invoke(main, ["--local", str(f)])
        assert result.exit_code == 2
        assert "is a file" in result.output
        mock_assessment.assert_not_called()

    def test_metadata_does_not_exist(self, runner, mock_assessment, tmp_path):
        result = runner.invoke(
            main, ["--repo", REPO, "--metadata", str(tmp_path / "nope.json")]
        )
        assert result.exit_code == 2
        mock_assessment.assert_not_called()

    def test_metadata_is_a_directory(self, runner, mock_assessment, tmp_path):
        result = runner.invoke(main, ["--repo", REPO, "--metadata", str(tmp_path)])
        assert result.exit_code == 2
        assert "is a directory" in result.output
        mock_assessment.assert_not_called()
        
    @pytest.mark.parametrize("test_id", ["RSFC-99-9", "rsfc-01-1", "foo"])
    def test_unknown_test_id(self, runner, mock_assessment, test_id):
        result = runner.invoke(main, ["--repo", REPO, "--id", test_id])
        assert result.exit_code == 2
        assert f"Unknown test id '{test_id}'" in result.output
        assert "RSFC-01-1" in result.output  # lists the valid ids
        mock_assessment.assert_not_called()

    @pytest.mark.parametrize("test_id", REMOTE_ONLY_TESTS)
    def test_remote_only_id_with_local(self, runner, mock_assessment, local_repo, test_id):
        result = runner.invoke(main, ["--local", local_repo, "--id", test_id])
        assert result.exit_code == 2
        assert f"Test '{test_id}' is only available for remote repositories" in result.output
        mock_assessment.assert_not_called()

    @pytest.mark.parametrize("repo", [
        "this-is-not-a-url",
        "github.com/owner/repo",          # no scheme
        "ftp://github.com/owner/repo",    # wrong scheme
        "https://github.com/owner",       # no repo name
        "https://github.com/",
        "https://",
    ])
    def test_repo_that_is_not_a_repo_url(self, runner, mock_assessment, repo):
        result = runner.invoke(main, ["--repo", repo])
        assert result.exit_code == 2
        assert "'--repo' must be a repository URL" in result.output
        mock_assessment.assert_not_called()

    def test_w3id_that_resolves_to_a_non_repo_url(self, runner, mock_assessment):
        with patch("rsfc.utils.rsfc_helpers.resolve_w3id", return_value="https://example.org/"):
            result = runner.invoke(main, ["--repo", "https://w3id.org/my-software"])
        assert result.exit_code == 2
        assert "got 'https://example.org/'" in result.output  # shows the resolved URL
        mock_assessment.assert_not_called()

    def test_unknown_option(self, runner, mock_assessment):
        result = runner.invoke(main, ["--repo", REPO, "--does-not-exist"])
        assert result.exit_code == 2
        mock_assessment.assert_not_called()


# --------------------------------------------------------------------------- #
# VALID combinations: reach start_assessment with the right arguments
# --------------------------------------------------------------------------- #
class TestValidInputs:

    def test_minimal_remote_repo(self, runner, mock_assessment):
        result = runner.invoke(main, ["--repo", REPO])
        assert result.exit_code == 0, result.output
        mock_assessment.assert_called_once_with(
            REPO, None, None, False, None, None, None, False, "remote", None
        )

    def test_remote_repo_with_all_options(self, runner, mock_assessment, tmp_path):
        md = tmp_path / "somef.json"
        md.write_text("{}")
        result = runner.invoke(
            main,
            ["--repo", REPO, "-b", "dev", "--ftr", "--id", "RSFC-01-1",
             "--metadata", str(md), "-t", "tok", "-s"],
        )
        assert result.exit_code == 0, result.output
        mock_assessment.assert_called_once_with(
            REPO, "dev", None, True, "RSFC-01-1", str(md), "tok", True, "remote", None
        )

    def test_repo_with_tag(self, runner, mock_assessment):
        result = runner.invoke(main, ["--repo", REPO, "-v", "v2.0.0"])
        assert result.exit_code == 0
        assert mock_assessment.call_args.args[2] == "v2.0.0"

    def test_local(self, runner, mock_assessment, local_repo):
        result = runner.invoke(main, ["--local", local_repo])
        assert result.exit_code == 0, result.output
        args = mock_assessment.call_args.args
        assert args[0] == local_repo
        assert args[8] == "local"
        assert args[9] is None

    def test_local_with_local_test_id(self, runner, mock_assessment, local_repo):
        result = runner.invoke(main, ["--local", local_repo, "--id", "RSFC-08-1"])
        assert result.exit_code == 0, result.output
        assert mock_assessment.call_args.args[4] == "RSFC-08-1"

    @pytest.mark.parametrize("repo", [
        "http://github.com/owner/repo",
        "https://github.com/owner/repo/",
        "https://gitlab.com/group/sub/project",
        "https://code.myuni.org/group/project",   # self-hosted GitLab
    ])
    def test_valid_repo_urls(self, runner, mock_assessment, repo):
        result = runner.invoke(main, ["--repo", repo])
        assert result.exit_code == 0, result.output
        mock_assessment.assert_called_once()

    def test_git_suffix_is_removed(self, runner, mock_assessment):
        result = runner.invoke(main, ["--repo", REPO + ".git"])
        assert result.exit_code == 0
        assert mock_assessment.call_args.args[0] == REPO

    def test_w3id_is_resolved(self, runner, mock_assessment):
        with patch(
            "rsfc.utils.rsfc_helpers.resolve_w3id", return_value=REPO + ".git"
        ) as resolve:
            result = runner.invoke(main, ["--repo", "https://w3id.org/my-software"])
        assert result.exit_code == 0
        resolve.assert_called_once_with("https://w3id.org/my-software")
        assert mock_assessment.call_args.args[0] == REPO


# --------------------------------------------------------------------------- #
# Output and errors from the core
# --------------------------------------------------------------------------- #
class TestOutputAndErrors:

    def test_saves_json_and_prints_table(self, runner, mock_assessment, isolated_cwd):
        result = runner.invoke(main, ["--repo", REPO])
        assert result.exit_code == 0
        out = isolated_cwd / "rsfc_output" / "rsfc_assessment.json"
        assert json.loads(out.read_text()) == FAKE_ASSESSMENT
        assert FAKE_TABLE in result.output

    def test_overwrites_previous_json(self, runner, mock_assessment, isolated_cwd):
        out_dir = isolated_cwd / "rsfc_output"
        out_dir.mkdir()
        (out_dir / "rsfc_assessment.json").write_text('{"old": true}')
        runner.invoke(main, ["--repo", REPO])
        assert json.loads((out_dir / "rsfc_assessment.json").read_text()) == FAKE_ASSESSMENT

    def test_rate_limit_exits_with_code_1(self, runner):
        with patch(
            "rsfc.rsfc_core.start_assessment",
            side_effect=GithubRateLimitExceeded("GitHub rate limit exceeded."),
        ):
            result = runner.invoke(main, ["--repo", REPO])
        assert result.exit_code == 1
        assert "rate limit" in result.output
        assert "token" in result.output.lower()

    def test_repo_not_found_exits_without_traceback(self, runner):
        msg = "Repository 'https://github.com/o/nope' not found (HTTP 404)."
        with patch("rsfc.rsfc_core.start_assessment", side_effect=RepositoryNotFoundError(msg)):
            result = runner.invoke(main, ["--repo", "https://github.com/o/nope"])
        assert result.exit_code == 1
        assert msg in result.output
        assert "Traceback" not in result.output
        assert isinstance(result.exception, SystemExit)  # controlled exit, not an uncaught exception
        
    def test_unsupported_forge_exits_without_traceback(self, runner):
        msg = "Unsupported or undetectable forge for host 'bitbucket.org'"
        with patch("rsfc.rsfc_core.start_assessment", side_effect=UnsupportedRepositoryError(msg)):
            result = runner.invoke(main, ["--repo", "https://bitbucket.org/owner/repo"])
        assert result.exit_code == 1
        assert msg in result.output
        assert "Traceback" not in result.output
        assert isinstance(result.exception, SystemExit)

    def test_unresolvable_w3id_is_rejected(self, runner, mock_assessment):
        with patch("rsfc.utils.rsfc_helpers.resolve_w3id", return_value=None):
            result = runner.invoke(main, ["--repo", "https://w3id.org/broken"])
        mock_assessment.assert_not_called()
        assert result.exit_code == 1
        assert "Could not resolve w3id 'https://w3id.org/broken'" in result.output
        assert "Traceback" not in result.output


@pytest.fixture
def mock_zenodo():
    """Mock the Zenodo lookup: the record points to REPO at tag v1.0.0."""
    record = SimpleNamespace(repository_url=REPO, tag="v1.0.0", doi_url=DOI_URL)
    with patch("rsfc.harvesters.zenodo_harvester.ZenodoHarvester", return_value=record) as m:
        yield m


class TestZenodoInput:

    @pytest.mark.parametrize("zenodo", [
        "10.5281/zenodo.123",
        "https://doi.org/10.5281/zenodo.123",
        "https://zenodo.org/records/123",
        "https://zenodo.org/record/123",
    ])
    def test_zenodo_input_analyzes_the_linked_repo_and_tag(self, runner, mock_assessment,
                                                           mock_zenodo, zenodo):
        result = runner.invoke(main, ["--repo", zenodo, "-t", "tok"])
        assert result.exit_code == 0, result.output
        mock_zenodo.assert_called_once_with(zenodo)
        mock_assessment.assert_called_once_with(
            REPO, None, "v1.0.0", False, None, None, "tok", False, "remote", DOI_URL
        )
        assert f"Zenodo record points to {REPO} (tag v1.0.0)" in result.output

    def test_regular_repo_does_not_query_zenodo(self, runner, mock_assessment, mock_zenodo):
        result = runner.invoke(main, ["--repo", REPO])
        assert result.exit_code == 0, result.output
        mock_zenodo.assert_not_called()
        assert mock_assessment.call_args.args[9] is None  # no DOI

    def test_w3id_that_resolves_to_zenodo(self, runner, mock_assessment, mock_zenodo):
        with patch("rsfc.utils.rsfc_helpers.resolve_w3id",
                   return_value="https://zenodo.org/records/123"):
            result = runner.invoke(main, ["--repo", "https://w3id.org/my-software"])
        assert result.exit_code == 0, result.output
        mock_zenodo.assert_called_once_with("https://zenodo.org/records/123")
        assert mock_assessment.call_args.args[0] == REPO

    @pytest.mark.parametrize("opt,branch,tag", [
        (["-b", "dev"], "dev", None),
        (["-v", "v2.0.0"], None, "v2.0.0"),
    ], ids=["branch", "tag"])
    def test_branch_or_tag_override_the_record_tag(self, runner, mock_assessment, mock_zenodo,
                                                   opt, branch, tag):
        result = runner.invoke(main, ["--repo", "10.5281/zenodo.123", *opt])
        assert result.exit_code == 0, result.output
        args = mock_assessment.call_args.args
        assert (args[1], args[2]) == (branch, tag)

    def test_record_without_tag(self, runner, mock_assessment, mock_zenodo):
        mock_zenodo.return_value.tag = None
        result = runner.invoke(main, ["--repo", "10.5281/zenodo.123"])
        assert result.exit_code == 0, result.output
        assert mock_assessment.call_args.args[2] is None
        assert "(tag" not in result.output

    def test_zenodo_error_exits_without_traceback(self, runner, mock_assessment):
        msg = "No GitHub/GitLab repository found in the Zenodo record '10.5281/zenodo.123'."
        with patch("rsfc.harvesters.zenodo_harvester.ZenodoHarvester",
                   side_effect=ZenodoRecordError(msg)):
            result = runner.invoke(main, ["--repo", "10.5281/zenodo.123"])
        assert result.exit_code == 1
        assert msg in result.output
        assert "Traceback" not in result.output
        mock_assessment.assert_not_called()

    def test_zenodo_input_with_local(self, runner, mock_assessment, mock_zenodo, local_repo):
        result = runner.invoke(main, ["--repo", "10.5281/zenodo.123", "--local", local_repo])
        assert result.exit_code == 2
        assert "at the same time" in result.output
        mock_zenodo.assert_not_called()