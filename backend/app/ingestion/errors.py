"""Ingestion error types."""


class DeterministicIngestionError(Exception):
    """A failure that would repeat on every attempt (bad data, missing file or column).

    The job fails immediately with no automatic retry (spec 6.3).
    """
