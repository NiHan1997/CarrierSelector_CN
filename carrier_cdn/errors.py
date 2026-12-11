class DynamicError(ValueError):
    """Base error for the dynamic provider."""


class IndexError(DynamicError):
    """The dynamic profile index is missing or malformed."""


class OfflineCacheMiss(DynamicError):
    """The requested bundle is not in the verified cache and network is off."""


class NetworkError(DynamicError):
    """A transient metadata/network failure, not a data-integrity failure."""


class IntegrityError(DynamicError):
    """A cache entry, bundle or signature failed verification."""
