"""PyInstaller runtime hook: keep Tk from opening its macOS console window.

Finder launches the app without a terminal, which is exactly when Tk creates
the console. CarrierSelector does not use it; the Tcl/Tk build honors
TK_NO_CONSOLE before any Tk interpreter is created. Inherited environment
variables that could force a console or add external Tcl search paths are
removed so the interpreter stays inside the bundle.
"""
import os

for name in ("TK_CONSOLE", "TCLLIBPATH", "TCL9_0_TM_PATH", "TCL9_TM_PATH",
             "TCL9.0_TM_PATH"):
    os.environ.pop(name, None)
os.environ["TK_NO_CONSOLE"] = "1"
