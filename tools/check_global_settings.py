#!/usr/bin/env python3
"""Stops a build whose code could change Booster's global settings.

An app only reads them. Everything that is not a plain read fails here, a copy
of the context's pointer included, because what is done with it later cannot be
seen. The exceptions are listed below, one use each.

    python3 tools/check_global_settings.py [source folder, default rp/src]
"""
import os
import re
import sys

READS = {"settings_find_entry", "settings_print"}
EXCEPTIONS = {
    ("reset.c", "settings_erase"),        # the factory reset
    ("network.c", "settings_put_string"),  # the country, in RAM only: never saved
}
# The files that may name the sector: its declaration, its reader, the end of
# the lookup table before it, and the debug banner.
SECTOR_FILES = {"include/constants.h", "gconfig.c", "aconfig.c", "main.c"}

NOT_CODE = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"', re.S)
DECLARATION = re.compile(r"SettingsContext\s*\*\s*gconfig_getContext\s*\(\s*void\s*\)")
ARGUMENT = re.compile(r"(\w+)\s*\(\s*gconfig_getContext\s*\(\s*\)\s*[,)]")


def blank(match):
    """The same number of lines, so that line numbers hold."""
    return " " + "\n" * match.group().count("\n")


def problems(root):
    found, used = [], set()
    for folder, _, names in os.walk(root):
        for name in sorted(names):
            if not name.endswith((".c", ".h")):
                continue
            path = os.path.join(folder, name)
            relative = os.path.relpath(path, root).replace(os.sep, "/")
            with open(path, encoding="utf-8", errors="replace") as source:
                code = NOT_CODE.sub(blank, source.read())

            def report(position, what):
                found.append("%s:%d: %s" % (path, code.count("\n", 0, position) + 1, what))

            code = DECLARATION.sub(blank, code)
            calls = {m.start() + m.group().index("gconfig_getContext"): m.group(1)
                     for m in ARGUMENT.finditer(code)}
            for use in re.finditer(r"\bgconfig_getContext\b", code):
                call = calls.get(use.start())
                if call in READS:
                    continue
                if (relative, call) in EXCEPTIONS and (relative, call) not in used:
                    used.add((relative, call))
                    continue
                report(use.start(), "%s() on the global settings" % call if call
                       else "the global settings' context is handed on")
            if relative == "gconfig.c":
                for use in re.finditer(r"\bsettings_(save|erase|put_\w+)\b", code):
                    report(use.start(), "%s in gconfig.c" % use.group())
            if relative not in SECTOR_FILES:
                for use in re.finditer(r"\b_global_config_flash_start\b", code):
                    report(use.start(), "the global settings' flash sector is used")
    return found


if __name__ == "__main__":
    folder = sys.argv[1] if len(sys.argv) > 1 else "rp/src"
    if not os.path.isfile(os.path.join(folder, "gconfig.c")):
        sys.exit("ERROR: no gconfig.c in %s" % folder)
    bad = problems(folder)
    if bad:
        print("\n".join(bad))
        sys.exit("ERROR: an app only reads Booster's global settings and never changes them")
    print("The global settings are only read")
