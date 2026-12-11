"""Shared release identity; the core protocol version remains independent."""
APP_VERSION = "7.0.0"
GUI_VERSION_LABEL = APP_VERSION
WINDOW_TITLE = f"CarrierSelector {APP_VERSION}"

# Final-release manifests; the historical RC3/RC4/RC5 files stay untouched.
MANIFEST_NAME = f"CarrierSelector-{APP_VERSION}-SHA256.txt"
PROVENANCE_NAME = f"CarrierSelector-{APP_VERSION}-PROVENANCE.json"


def archive_name(system, target):
    return f"CarrierSelector-{APP_VERSION}-{system}-{target}.zip"

# Native macOS runtime verified with the complete suite.
MACOS_TCL_TK = "9.0.5"

def verify_macos_tk(root):
    versions = (str(root.tk.call("info", "patchlevel")),
                str(root.tk.call("package", "provide", "Tk")),
                str(root.tk.call("tk", "windowingsystem")))
    if versions != (MACOS_TCL_TK, MACOS_TCL_TK, "aqua"):
        raise RuntimeError(f"macOS requires Tcl/Tk {MACOS_TCL_TK} Aqua; found {versions}")
    return versions

def verify_frozen_macos_tk(bundle):
    """Reject Tcl/Tk loaded from outside the frozen macOS bundle."""
    import ctypes
    from pathlib import Path
    dyld = ctypes.CDLL(None)
    count = dyld._dyld_image_count
    count.argtypes = []
    count.restype = ctypes.c_uint32
    name = dyld._dyld_get_image_name
    name.argtypes = [ctypes.c_uint32]
    name.restype = ctypes.c_char_p
    required = {"libtcl9.0.dylib", "libtcl9tk9.0.dylib"}
    found = set()
    bundle = Path(bundle).resolve()
    for i in range(count()):
        value = name(i)
        if not value:
            continue
        path = Path(__import__("os").fsdecode(value))
        if path.name in required:
            if not path.resolve().is_relative_to(bundle):
                raise RuntimeError(f"External Tcl/Tk library in frozen app: {path}")
            found.add(path.name)
    if found != required:
        raise RuntimeError(f"Missing bundled Tcl/Tk libraries: {required-found}")
