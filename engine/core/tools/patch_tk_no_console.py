"""Allow an embedded Tk application to suppress Tk's macOS console window.

Tk opens a console window when it starts without a terminal and without a
startup script, which is exactly how a bundled GUI application is launched by
Finder. The console is not needed by CarrierSelector, and creating it forces
Tk to load console.tcl. The patch makes TK_NO_CONSOLE take precedence over the
automatic branch and over an inherited TK_CONSOLE; default behavior is
unchanged otherwise.

Usage: python3 patch_tk_no_console.py <tk source>/macosx/tkMacOSXInit.c
"""
import sys
from pathlib import Path

OLD = """\tif (getenv("TK_CONSOLE")) {
\t    shouldOpenConsole = true;
\t} else if (stdinIsNullish && Tcl_GetStartupScript(NULL) == NULL) {"""
NEW = """\tif (getenv("TK_NO_CONSOLE")) {
\t    shouldOpenConsole = false;
\t} else if (getenv("TK_CONSOLE")) {
\t    shouldOpenConsole = true;
\t} else if (stdinIsNullish && Tcl_GetStartupScript(NULL) == NULL) {"""
REDIRECT_OLD = """\t} else if (stdinIsNullish) {"""
REDIRECT_NEW = """\t} else if (getenv("TK_NO_CONSOLE") == NULL && stdinIsNullish) {"""


def main() -> int:
    path = Path(sys.argv[1])
    text = path.read_text()
    if NEW in text and REDIRECT_NEW in text:
        print(f"already patched: {path}")
        return 0
    if NEW not in text:
        if text.count(OLD) != 1:
            raise SystemExit(f"unexpected tkMacOSXInit.c layout: {text.count(OLD)} matches")
        text = text.replace(OLD, NEW)
    if REDIRECT_NEW not in text:
        if text.count(REDIRECT_OLD) != 1:
            raise SystemExit(f"unexpected redirection layout: {text.count(REDIRECT_OLD)} matches")
        text = text.replace(REDIRECT_OLD, REDIRECT_NEW)
    path.write_text(text)
    print(f"patched console suppression: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
