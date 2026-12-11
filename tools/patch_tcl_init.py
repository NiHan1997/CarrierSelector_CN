"""Keep the bundled init.tcl from adding the build prefix to auto_path.

Tcl compiles tcl_pkgPath from its configured prefix and init.tcl appends it to
auto_path. The app must not search (/opt/carrierselector/...) at runtime, so
the installed script is stripped of that block before packaging. Tcl modules
are still found bundle-relatively through ::tcl::tm::Defaults, which derives
its roots from [info library] and the executable location.

Usage: python3 patch_tcl_init.py <installed>/lib/tcl9.0/init.tcl
"""
import re
import sys
from pathlib import Path

PATTERN = re.compile(
    r"\tif \{\[info exists ::tcl_pkgPath\]\} \{ catch \{\n"
    r"\t    foreach Dir \$::tcl_pkgPath \{\n"
    r"\t\tif \{\$Dir ni \$::auto_path\} \{\n"
    r"\t\t    lappend ::auto_path \$Dir\n"
    r"\t\t\}\n"
    r"\t    \}\n"
    r"\t\}\}\n",
)
REPLACEMENT = "\t# tcl_pkgPath is intentionally not added: the app is self-contained.\n"


def main() -> int:
    path = Path(sys.argv[1])
    text = path.read_text()
    if REPLACEMENT in text:
        print(f"already patched: {path}")
        return 0
    new, count = PATTERN.subn(REPLACEMENT, text)
    if count != 1:
        raise SystemExit(f"unexpected init.tcl layout: {count} matches")
    path.write_text(new)
    print(f"patched init.tcl package path: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
