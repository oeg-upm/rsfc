class RSFCError(Exception):
    """Base class for RSFC errors that are shown to the user without a traceback."""
    pass


class GithubRateLimitExceeded(RSFCError):
    pass


class RepositoryNotFoundError(RSFCError):
    """The repository does not exist or is not accessible with the given credentials."""
    pass


class UnsupportedRepositoryError(RSFCError, ValueError):
    """The URL is not from GitHub or GitLab (including self-hosted GitLab).
    Also a ValueError, so existing 'except ValueError' handlers keep working."""
    pass


class ZenodoRecordError(RSFCError):
    """The Zenodo DOI is not valid, the record cannot be retrieved or it has no source repository."""
    pass