"""Dynamic Apple carrier-bundle provider for CarrierSelector 7.0.

The embedded catalog remains a compatibility fallback.  This package supplies
only profile metadata until the user selects a profile; the original signed
bundle is materialised from a verified cache or the exact Apple IPSW.
"""

from .errors import DynamicError, IndexError, OfflineCacheMiss, IntegrityError
from .provider import DynamicProvider

__all__ = [
    "DynamicError",
    "IndexError",
    "OfflineCacheMiss",
    "IntegrityError",
    "DynamicProvider",
]
