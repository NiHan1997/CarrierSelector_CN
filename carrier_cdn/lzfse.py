"""LZFSE decoding without silently weakening the image checks.

macOS uses the system libcompression through ctypes.  Other platforms use the
optional ``lzfse`` Python extension; if it is absent the caller must fail
closed, never return compressed bytes as if they were decoded.
"""

import ctypes
import sys

from .errors import DynamicError
from .util import require

COMPRESSION_LZFSE = 0x801


def _macos_decode(data: bytes, expected: int) -> bytes:
    lib = ctypes.CDLL("/usr/lib/libcompression.dylib")
    decode = lib.compression_decode_buffer
    decode.argtypes = [ctypes.c_void_p, ctypes.c_size_t,
                       ctypes.c_void_p, ctypes.c_size_t,
                       ctypes.c_void_p, ctypes.c_int]
    decode.restype = ctypes.c_size_t
    source = ctypes.create_string_buffer(data)
    target = ctypes.create_string_buffer(expected + 1)
    size = decode(target, expected + 1, source, len(data), None, COMPRESSION_LZFSE)
    require(size == expected, "LZFSE output size mismatch")
    return target.raw[:size]


def decode(data: bytes, expected: int) -> bytes:
    require(isinstance(expected, int) and expected > 0, "Invalid LZFSE size")
    if sys.platform == "darwin":
        return _macos_decode(data, expected)
    try:
        import lzfse  # type: ignore
    except ImportError as exc:
        raise DynamicError("LZFSE decoder is unavailable on this platform") from exc
    try:
        if hasattr(lzfse, "decompress"):
            result = lzfse.decompress(data)
        elif hasattr(lzfse, "decode"):
            result = lzfse.decode(data)
        else:
            raise DynamicError("Unsupported LZFSE Python API")
    except Exception as exc:
        raise DynamicError("LZFSE decoding failed") from exc
    require(isinstance(result, (bytes, bytearray)) and len(result) == expected,
            "LZFSE output size mismatch")
    return bytes(result)
