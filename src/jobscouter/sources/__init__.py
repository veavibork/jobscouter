"""Job board sources. Each one returns a list of Posting."""


class SourceError(Exception):
    """Raised when a source cannot be fetched or its response is unusable."""


class BoardNotFound(SourceError):
    """Raised when the source has no board with that name (HTTP 404)."""
