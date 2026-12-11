"""
Zenodo record lookup for Zenodo inputs in --repo (rsfc.harvesters.zenodo_harvester).

Same accepted inputs and repository detection as SOMEF's ZenodoDeposit.
The Zenodo API is always mocked; RECORD mimics a real API response.
"""

import copy
from unittest.mock import patch

import pytest
import requests

from rsfc.harvesters import zenodo_harvester as zh
from rsfc.utils.exceptions import ZenodoRecordError

RECORD_ID = "22943101"
API_URL = f"https://zenodo.org/api/records/{RECORD_ID}"
REPO = "https://github.com/KnowledgeCaptureAndDiscovery/somef"

# Trimmed version of a real Zenodo API response (record 22943101)
RECORD = {
    "id": 22943101,
    "doi": "10.5281/zenodo.22943101",
    "doi_url": "https://doi.org/10.5281/zenodo.22943101",
    "links": {"self_html": "https://zenodo.org/records/22943101"},
    "metadata": {
        "version": "0.11.4",
        "related_identifiers": [{
            "identifier": f"{REPO}/tree/0.11.4",
            "relation": "isSupplementTo",
            "resource_type": "software",
            "scheme": "url",
        }],
    },
}


def with_related(*identifiers):
    record = copy.deepcopy(RECORD)
    record["metadata"]["related_identifiers"] = [{"identifier": i} for i in identifiers]
    return record


@pytest.fixture
def zenodo_api(response_factory):
    """Patch requests.get in the harvester; returns the mock so tests can inspect it."""
    def _install(record=RECORD, status=200, side_effect=None):
        resp = response_factory(status, json_data=record)
        return patch.object(zh.requests, "get", return_value=resp, side_effect=side_effect)
    return _install


class TestAcceptedInputs:

    @pytest.mark.parametrize("doi", [
        "10.5281/zenodo.22943101",
        "https://doi.org/10.5281/zenodo.22943101",
        "https://zenodo.org/records/22943101",
        "https://zenodo.org/record/22943101",
        "DOI: 10.5281/ZENODO.22943101",
    ])
    def test_valid_formats(self, zenodo_api, doi):
        with zenodo_api() as get:
            record = zh.ZenodoHarvester(doi)
        get.assert_called_once_with(API_URL, timeout=30)
        assert record.repository_url == REPO
        assert record.tag == "0.11.4"
        assert record.doi_url == "https://doi.org/10.5281/zenodo.22943101"

    @pytest.mark.parametrize("doi", [
        "",
        None,
        "10.1000/xyz123",                        # DOI, but not from Zenodo
        "https://github.com/owner/repo",
        "https://zenodo.org/communities/abc",
    ])
    def test_invalid_formats_make_no_request(self, zenodo_api, doi):
        with zenodo_api() as get:
            with pytest.raises(ZenodoRecordError):
                zh.ZenodoHarvester(doi)
        get.assert_not_called()


class TestRepositoryDetection:

    @pytest.mark.parametrize("identifier,url,tag", [
        (f"{REPO}/tree/0.11.4", REPO, "0.11.4"),
        (f"{REPO}", REPO, None),
        (f"{REPO}.git", REPO, None),
        ("https://gitlab.com/group/project/-/tree/v1.2", "https://gitlab.com/group/project", "v1.2"),
        ("https://gitlab.com/group/project", "https://gitlab.com/group/project", None),
    ])
    def test_repository_and_tag(self, zenodo_api, identifier, url, tag):
        with zenodo_api(with_related(identifier)):
            record = zh.ZenodoHarvester("10.5281/zenodo.22943101")
        assert (record.repository_url, record.tag) == (url, tag)

    def test_first_supported_repository_wins(self, zenodo_api):
        record_data = with_related("https://arxiv.org/abs/1234", f"{REPO}/tree/v1",
                                   "https://github.com/other/repo")
        with zenodo_api(record_data):
            record = zh.ZenodoHarvester("10.5281/zenodo.22943101")
        assert (record.repository_url, record.tag) == (REPO, "v1")

    @pytest.mark.parametrize("related", [
        [],
        ["https://arxiv.org/abs/1234"],
        ["https://codeberg.org/owner/repo"],     # supported by SOMEF, not by RSFC
        ["https://bitbucket.org/owner/repo"],
    ], ids=["none", "not_a_repo", "codeberg", "bitbucket"])
    def test_no_supported_repository(self, zenodo_api, related):
        with zenodo_api(with_related(*related)):
            with pytest.raises(ZenodoRecordError, match="No GitHub/GitLab repository"):
                zh.ZenodoHarvester("10.5281/zenodo.22943101")

    def test_record_without_metadata(self, zenodo_api):
        with zenodo_api({"id": 1}):
            with pytest.raises(ZenodoRecordError, match="No GitHub/GitLab repository"):
                zh.ZenodoHarvester("10.5281/zenodo.1")

    def test_doi_url_built_from_doi(self, zenodo_api):
        record_data = copy.deepcopy(RECORD)
        del record_data["doi_url"]
        with zenodo_api(record_data):
            record = zh.ZenodoHarvester("10.5281/zenodo.22943101")
        assert record.doi_url == "https://doi.org/10.5281/zenodo.22943101"


class TestApiErrors:

    @pytest.mark.parametrize("status", [404, 410, 500])
    def test_http_errors(self, zenodo_api, status):
        with zenodo_api(status=status):
            with pytest.raises(ZenodoRecordError, match="Cannot retrieve the Zenodo record"):
                zh.ZenodoHarvester("10.5281/zenodo.22943101")

    @pytest.mark.parametrize("exc", [requests.Timeout, requests.ConnectionError])
    def test_network_errors(self, zenodo_api, exc):
        with zenodo_api(side_effect=exc):
            with pytest.raises(ZenodoRecordError, match="Cannot retrieve the Zenodo record"):
                zh.ZenodoHarvester("10.5281/zenodo.22943101")

    def test_response_is_not_json(self, zenodo_api):
        with zenodo_api() as get:
            get.return_value.json.side_effect = ValueError("not json")
            with pytest.raises(ZenodoRecordError, match="Unexpected response"):
                zh.ZenodoHarvester("10.5281/zenodo.22943101")