"""Job board sources. Each one returns a list of Posting."""


class SourceError(Exception):
    """Raised when a source cannot be fetched or its response is unusable."""
