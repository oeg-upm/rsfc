import re

import requests

from rsfc.utils import constants
from rsfc.utils.exceptions import ZenodoRecordError


class ZenodoHarvester:

    def __init__(self, doi):
        if not doi:
            raise ZenodoRecordError("Missing Zenodo DOI.")

        match = re.search(constants.REGEX_ZENODO_RECORD_ID, doi, re.IGNORECASE)
        if not match:
            raise ZenodoRecordError(
                f"Not a Zenodo DOI: '{doi}'. Expected 10.5281/zenodo.X, "
                "https://doi.org/10.5281/zenodo.X or https://zenodo.org/records/X."
            )

        self.doi = doi
        self.record_id = match.group(1)
        self.record = self.get_record()
        self.doi_url = self.get_doi_url()
        self.repository_url, self.tag = self.find_repository()

        if self.repository_url is None:
            raise ZenodoRecordError(
                f"No GitHub/GitLab repository found in the Zenodo record '{doi}'."
            )

    def get_record(self):
        url = f"{constants.ZENODO_API_BASE}/records/{self.record_id}"
        try:
            response = requests.get(url, timeout=30)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as e:
            raise ZenodoRecordError(f"Cannot retrieve the Zenodo record for '{self.doi}': {e}") from e
        except ValueError as e:
            # Response body is not JSON
            raise ZenodoRecordError(f"Unexpected response from Zenodo for '{self.doi}'.") from e

    def get_doi_url(self):
        if self.record.get("doi_url"):
            return self.record["doi_url"]
        if self.record.get("doi"):
            return f"https://doi.org/{self.record['doi']}"
        return None

    def find_repository(self):
        """
        Look for the source repository in related_identifiers.
        Returns (url, tag) or (None, None).
        """
        metadata = self.record.get("metadata") or {}
        for rel in metadata.get("related_identifiers") or []:
            match = re.match(constants.REGEX_ZENODO_REPOSITORY, rel.get("identifier") or "")
            if match:
                url = re.sub(r"\.git$", "", match.group(1))
                return url, match.group(2)
        return None, None