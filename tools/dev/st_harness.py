#!/usr/bin/env python3
"""Run the ST-side command-path tests (sttest.s) on the hardware.

Builds a temporary copy of the tree (tools/dev/builds/sttree) with sttest.s in
place of userfw.s, assembles the cartridge image, flashes the release firmware
from that copy, reboots the ST through the sentinel so it runs the new
cartridge code, starts the tests as [F]irmware does, and reads the results from
the shared variables. Everything goes through the probe. Never touches the
working tree. Leaves the test firmware on the RP; flash the real one afterwards
(`tools/dev/flash.sh release`). --debug tests the debug firmware instead, which
download_harness.py needs; --connect-race always does, and reads its log:
`tools/dev/console.py watch` must be running for it.

    python3 tools/dev/st_harness.py                 # build, flash, reboot the ST, run
    python3 tools/dev/st_harness.py --oversize      # also send the oversize frame (T5)
    python3 tools/dev/st_harness.py --long          # also run the 3000 x 1 KB burst (T6)
    python3 tools/dev/st_harness.py --no-build      # reuse the last build and flash
    python3 tools/dev/st_harness.py --no-build --no-flash --no-reboot   # run again at once
    python3 tools/dev/st_harness.py --label before  # name the report
    python3 tools/dev/st_harness.py --connect-race  # the ST's boot commands during the RP's Wi-Fi connect
    python3 tools/dev/st_harness.py --mste 16c      # a Mega STE at 16 MHz with the cache for the run
    python3 tools/dev/st_harness.py --no-mark       # a Falcon whose 68030 may cache the cartridge (T7)
    python3 tools/dev/st_harness.py --no-mark --no-guard   # its control: no command may arrive

The tests: T0 what the cartridge hands over (the return address into TOS, the
machine), T1 the flags each sender returns with, T2 the registers each send
changes, T3 100 small commands, T4 10 commands of 1 KB, T5 an oversize frame
and then an ordinary command, T6 a long burst of 1 KB commands. On a Mega STE
T0 also reports the speed and cache at the handover, which must be the user's
setting; --mste sets them for the run (8, 16 or 16c), as the user would, and
the ST's closing reboot keeps whatever the reset leaves. T7 (--no-mark) clears
TOS's "cache inhibit" mark of the cartridge on a 68030 and turns the data cache
off, and every other test runs so. Exits 0 when every check passes. Writes tools/dev/logs/st-harness-<label>-<time>.json.
"""

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
DEV = HERE
LOG = os.path.join(DEV, "logs", "console.log")
TREE = os.path.join(DEV, "builds", "sttree")
sys.path.insert(0, DEV)
import swd  # noqa: E402

CMD_RESET, CMD_NOP, CMD_START = 1, 0, 4
CMD_SET_SHARED_VAR = 0xFF00

# The results sttest.s keeps in the shared variables, in its order: each has four,
# its number and three values, after the two that the ST sets at every boot.
REPORTS = [0x7F10, 0x7F00, 0x7F11, 0x7F02, 0x7F04, 0x7F07, 0x7F09, 0x7F0B, 0x7F1F, 0x7F0E,
           0x7F12, 0x7F7F]
FIRST_RESULT = 2


# The temporary tree sits inside the repository, so without this its builds
# would carry the same git build ID as the real firmware, and the ELF cache
# (tools/dev/builds/elf/<type>-<id>.elf) would hand swd.py the wrong program.
STTEST_ENV = dict(os.environ, RELEASE_BUILD_ID="sttest-" + subprocess.run(
    ["git", "rev-parse", "--short=7", "HEAD"], cwd=REPO, capture_output=True,
    text=True).stdout.strip())


def run(*args, cwd=REPO, timeout=900, env=None):
    if env is None and any("flash.sh" in str(a) for a in args):
        env = STTEST_ENV
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                       timeout=timeout, env=env)
    return p.returncode, p.stdout + p.stderr


def lost_headers(elf):
    """(the command of the last frame whose header arrived whole, how many headers
    came after it without their bit 0), from the capture ring."""
    defs = swd.include_defines()
    header = defs["PROTOCOL_HEADER"]
    words = [s ^ defs["CHANDLER_ADDRESS_HIGH_BIT"] for s in swd.ring_snapshot(elf)[0]]
    whole = [i for i, word in enumerate(words[:-1]) if word == header]
    last = whole[-1] if whole else -1
    return words[last + 1] if whole else None, words[last + 1:].count(header & ~1)


class LogCursor:
    def __init__(self):
        self.pos = os.path.getsize(LOG) if os.path.exists(LOG) else 0

    def new(self):
        size = os.path.getsize(LOG)
        with open(LOG, "rb") as f:
            f.seek(self.pos if size >= self.pos else 0)
            return f.read().decode("utf-8", "replace")

    def wait(self, pattern, timeout):
        end = time.time() + timeout
        while time.time() < end:
            if re.search(pattern, self.new()):
                return True
            time.sleep(0.25)
        return False


MSTE_SETTINGS = {"8": 0, "16": 2, "16c": 3}   # $FFFF8E21: bit 1 16 MHz, bit 0 the cache


def mste_setting(reg):
    # Only bits 1-0 are the register; the rest read back as whatever the bus held.
    return f"{'16' if reg & 2 else '8'} MHz, cache {'on' if reg & 1 else 'off'}"


def build(oversize, long_burst=False, mste=-1, no_mark=False, no_guard=False, kind="release"):
    print("build: temporary tree with sttest.s as userfw.s")
    if os.path.exists(TREE):
        shutil.rmtree(TREE)
    # shutil.copy, not copytree's default copy2: fresh modification times, or
    # the incremental build dir keeps objects built from an earlier copy that
    # are newer than the repo's sources (a stale commemul.o was linked once).
    shutil.copytree(os.path.join(REPO, "target", "atarist"),
                    os.path.join(TREE, "target", "atarist"),
                    ignore=shutil.ignore_patterns("build", "dist"),
                    copy_function=shutil.copy)
    shutil.copytree(os.path.join(REPO, "rp", "src"), os.path.join(TREE, "rp", "src"),
                    copy_function=shutil.copy)
    src = open(os.path.join(HERE, "sttest.s")).read()
    with open(os.path.join(TREE, "target", "atarist", "src", "userfw.s"), "w") as f:
        f.write(f"STTEST_OVERSIZE equ {1 if oversize else 0}\n"
                f"STTEST_LONG equ {1 if long_burst else 0}\n"
                f"STTEST_MSTE equ {mste}\n"
                f"STTEST_NOMARK equ {1 if no_mark else 0}\n"
                f"SENDER_GUARD equ {0 if no_guard else 1}\n" + src)
    at = os.path.join(TREE, "target", "atarist")
    env = dict(os.environ, STCMD_NO_TTY="1")
    rc, out = run("./build.sh", at, "release", cwd=at, env=env)
    if rc != 0:
        sys.exit("m68k build failed:\n" + out[-3000:])
    print("  " + [l for l in out.splitlines() if "Cartridge code" in l][0])
    rc, out = run(os.path.join(DEV, "flash.sh"), kind, "--src",
                  os.path.join(TREE, "rp", "src"), "--build-only")
    if rc != 0:
        sys.exit("RP build failed:\n" + out[-3000:])
    print("  " + out.strip().splitlines()[-1])


def elf_path(kind="release"):
    rc, out = run(os.path.join(DEV, "flash.sh"), kind, "--src",
                  os.path.join(TREE, "rp", "src"), "--build-only")
    m = re.search(r"Built \S+ \S+: (\S+)/rp\.uf2", out)
    return os.path.join(m.group(1), "rp.elf")


def sentinel_addr(elf):
    base = swd.cartridge_window(elf)
    return base + swd.header_defines(
        os.path.join(REPO, "rp", "src", "include", "chandler.h"))["CHANDLER_CMD_SENTINEL_OFFSET"]


def write_sentinel(addr, value):
    swapped = ((value << 16) | (value >> 16)) & 0xFFFFFFFF
    swd.openocd(f"mww 0x{addr:08x} 0x{swapped:08x}")


def st_in_menu_loop(elf):
    """The ST's menu loop reads the framebuffer every vsync: ROM4 DMA
    channel 1's read address moves inside it."""
    base = swd.cartridge_window(elf)
    defs = swd.include_defines()
    lo = base + defs["DISPLAY_BUFFER_OFFSET"]
    hi = base + 0x10000
    out = swd.openocd(*(["mdw 0x50000040", "sleep 25"] * 6), check=False)
    addrs = [int(v, 16) for v in re.findall(r"0x50000040: ([0-9a-f]+)", out)]
    inside = {a for a in addrs if lo <= a < hi}
    return len(inside) >= 2


def wait_st_menu(elf, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if st_in_menu_loop(elf):
            return True
        time.sleep(1.0)
    return False


def variables_address(elf):
    return swd.cartridge_window(elf) + swd.include_defines()["CHANDLER_SHARED_VARIABLES_OFFSET"]


def variables(elf):
    """The shared variables as the ST reads them: longs of two RP-order words."""
    data = swd.read_memory(variables_address(elf), (FIRST_RESULT + 4 * len(REPORTS)) * 4)
    return [hi << 16 | lo for hi, lo in struct.iter_unpack("<HH", data)]


def clear_variables(elf, first):
    count = FIRST_RESULT + 4 * len(REPORTS) - first
    swd.openocd(f"mww 0x{variables_address(elf) + first * 4:08x} 0 {count}")


def parse_reports(values):
    """{number: [d3, d4, d5]} of the results that have arrived."""
    return {number: values[at + 1:at + 4] for number, at in
            zip(REPORTS, range(FIRST_RESULT, len(values), 4)) if values[at] == number}


def wait_report(elf, number, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if number in parse_reports(variables(elf)):
            return True
        time.sleep(1.0)
    return False


def wait_rp_menu(elf, timeout):
    """The RP's menu is drawn once Wi-Fi is up or has failed, just before its main loop."""
    end = time.time() + timeout
    while time.time() < end:
        rc, out = run(sys.executable, os.path.join(DEV, "swd.py"), "text", "--elf", elf)
        if rc == 0 and "Select an option" in out:
            return True
        time.sleep(1.0)
    return False


REGS = ["d1", "d2", "d3", "d4", "d5", "d6", "d7", "a0", "a1", "a2", "a3", "a4"]


def regs(mask):
    return ",".join(r for i, r in enumerate(REGS) if mask >> i & 1) or "none"


def stamp(line):
    h, m, rest = line[11:23].split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)


def connect_race(elf, sent, label):
    """Reboot the ST and then the RP: the ST's boot commands (detect_hw,
    get_tos_version) arrive while the RP is joining Wi-Fi."""
    print("reboot the ST and the RP together")
    cur = LogCursor()
    write_sentinel(sent, CMD_RESET)
    time.sleep(0.3)
    run(sys.executable, os.path.join(DEV, "swd.py"), "reset")
    ok = cur.wait(r"Start the app loop", 200)
    back = wait_st_menu(elf, 60)
    lines = cur.new().splitlines()
    def first(pat):
        for l in lines:
            if re.search(pat, l):
                return stamp(l)
        return None
    t = {"connect_start": first(r"Connecting to SSID"), "connected": first(r"Connected\. Check"),
         "loop": first(r"Start the app loop"),
         "var0": first(r"Setting shared variable 0 "), "var1": first(r"Setting shared variable 1 ")}
    base = t["connect_start"]
    rel = {k: (round(v - base, 3) if v is not None and base is not None else None) for k, v in t.items()}
    print(f"  seconds from the start of the Wi-Fi connect: {rel}")
    during = None not in (t["var0"], t["connected"]) and t["var0"] < t["connected"]
    gap = round(t["var1"] - t["var0"], 3) if None not in (t["var0"], t["var1"]) else None
    print(f"  ST boot commands during the connect: {during}; var0 -> var1: {gap} s; "
          f"RP loop reached: {ok}; ST back in menu: {back}")
    report = os.path.join(DEV, "logs", f"st-harness-{label}-{time.strftime('%Y%m%d-%H%M%S')}.json")
    with open(report, "w") as f:
        json.dump({"label": label, "timeline": rel, "during_connect": during,
                   "var0_to_var1_s": gap, "loop": ok, "st_back": back}, f, indent=2)
    print(f"report: {report}")
    return 0


def reboot_st(elf, sent):
    """Reboot the ST through the sentinel so it runs the new cartridge code, and
    check that it published its machine and TOS, which it returns."""
    print("reboot the ST so it runs the new cartridge code")
    clear_variables(elf, 0)
    write_sentinel(sent, CMD_RESET)
    time.sleep(0.6)
    write_sentinel(sent, CMD_NOP)
    if not wait_st_menu(elf, 60):
        sys.exit("the ST did not come back to the setup menu")
    print("  ST back in the setup menu")
    machine, tos = variables(elf)[:2]
    print(f"  after boot: machine 0x{machine:08x}, TOS 0x{tos:08x}")
    if not tos:
        sys.exit("the ST did not publish its TOS at this boot: it did not run the cartridge's start")
    return {0: machine, 1: tos}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--oversize", action="store_true")
    ap.add_argument("--long", action="store_true", help="also run T6, a 3000 x 1 KB burst")
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--no-flash", action="store_true", help="use what the RP runs now")
    ap.add_argument("--no-reboot", action="store_true",
                    help="the ST already sits in the setup menu with this cartridge code "
                         "(after a run): start the tests at once")
    ap.add_argument("--mste", choices=sorted(MSTE_SETTINGS),
                    help="on a Mega STE, the speed and cache for the run (with the build)")
    ap.add_argument("--no-mark", action="store_true",
                    help="on a 68030, without TOS's \"cache inhibit\" mark of the cartridge, "
                         "the data cache off (T7)")
    ap.add_argument("--no-guard", action="store_true",
                    help="the senders without their 68030 protection, the control for --no-mark")
    ap.add_argument("--debug", action="store_true", help="test the debug firmware instead")
    ap.add_argument("--label", default="run")
    ap.add_argument("--connect-race", action="store_true",
                    help="reboot the ST and the RP together, so the ST's boot "
                         "commands land during the RP's Wi-Fi connect")
    args = ap.parse_args()
    if args.no_guard and not args.no_mark:
        ap.error("--no-guard is the control for --no-mark: give both")
    if args.no_mark and args.oversize:
        ap.error("--oversize sends its frame outside the senders, without their protection: "
                 "it proves nothing with --no-mark")
    if args.no_guard and args.long:
        ap.error("--long would keep the control retrying for half an hour: leave it out")

    kind = "debug" if args.connect_race or args.debug else "release"
    if not args.no_build:
        build(args.oversize, args.long, MSTE_SETTINGS.get(args.mste, -1), args.no_mark,
              args.no_guard, kind)
    elf = elf_path(kind)

    if not args.no_flash:
        print("flash")
        rc, out = run(os.path.join(DEV, "flash.sh"), kind, "--src",
                      os.path.join(TREE, "rp", "src"))
        if rc != 0:
            sys.exit("flash failed:\n" + out[-2000:])
        if not wait_rp_menu(elf, 200):
            sys.exit("the RP did not reach its setup menu")
    sent = sentinel_addr(elf)
    svars = {}
    if args.no_reboot:
        print("the ST is in the setup menu with this cartridge code already: no reboot")
    else:
        svars = reboot_st(elf, sent)

    if args.connect_race:
        return connect_race(elf, sent, args.label)


    print("run the test ([F]irmware)")
    clear_variables(elf, FIRST_RESULT)
    t0 = time.time()
    write_sentinel(sent, CMD_START)
    time.sleep(1.0)
    write_sentinel(sent, CMD_NOP)      # so the ST's closing reboot lands in the menu
    lost = []
    if args.no_guard:
        print("  the control: the ST will seem stuck for some minutes, and is meant to. Do not "
              "flash or reset\n  anything before this ends: it runs from the cartridge")
        wait_report(elf, 0x7F11, 60)              # the last one with the mark
        for _ in range(3):
            time.sleep(3)
            try:
                lost.append(lost_headers(elf))
            except swd.SwdError as e:             # one good read of the three is enough
                print(f"  the capture ring was not read: {e}")
        done = wait_st_menu(elf, 420)             # it gives up each command, then reboots
    else:
        done = wait_report(elf, 0x7F7F, 240)
    elapsed = time.time() - t0
    rep = parse_reports(variables(elf))           # a restart of the RP would have lost them
    back = wait_st_menu(elf, 60) if done else False
    rc, running = run(sys.executable, os.path.join(DEV, "swd.py"), "running", elf,
                      "--timeout", "5")

    def val(cid, i, default=None):
        v = rep.get(cid, [])
        return v[i] if len(v) > i else default

    result = {"label": args.label, "done": done, "svars_after_boot": {str(k): v for k, v in svars.items() if k < 3},
              "seconds": round(elapsed, 1), "st_back_in_menu": back, "rp_running": rc == 0,
              "reports": {hex(k): v for k, v in sorted(rep.items())}}
    checks = []

    def check(name, ok, detail):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        print(f"  {'PASS' if ok else 'FAIL'}  {name}: {detail}")

    print(f"\nresults ({elapsed:.1f} s)")
    ret, sp = val(0x7F10, 0), val(0x7F10, 1, 0)
    in_rom = ret is not None and (0xE00000 <= ret < 0xF00000 or 0xFC0000 <= ret < 0xFF0000)
    check("T0 handover returns into TOS", in_rom,
          f"(sp) = 0x{ret:08x}, sp = 0x{sp:08x}" if ret is not None else "no report")
    if 0x7F00 in rep:
        mch, tos, lf = (val(0x7F00, i, 0) for i in range(3))
        print(f"        T0 machine: _MCH 0x{mch:08x}, TOS {tos >> 8:x}.{tos & 0xff:02x}, _longframe {lf}")
        if mch == 0x00010010:  # a Mega STE: its speed and cache register
            print(f"        T0 Mega STE at the handover: {mste_setting(val(0x7F10, 2, 0))}")
            run_reg = val(0x7F7F, 1)
            if run_reg is not None:
                print(f"        Mega STE for the run: {mste_setting(run_reg)}")
            if args.mste:
                want = MSTE_SETTINGS[args.mste]
                check(f"the run's Mega STE setting is --mste {args.mste}",
                      run_reg is not None and run_reg & 3 == want,
                      mste_setting(run_reg) if run_reg is not None else "no report")
    if args.no_mark:
        before = val(0x7F11, 0)
        check("T7 a 68030 had the cartridge marked \"cache inhibit\"", before and before & 0x40,
              f"descriptor 0x{before:08x} at 0x{val(0x7F11, 1, 0):x}" if before else "no mark found")
        if args.no_guard:
            later = sorted(hex(c) for c in rep if c not in (0x7F10, 0x7F00, 0x7F11))
            check("T7 the control: no command arrives without the mark and the guard", not later,
                  f"arrived: {later or 'none'}")
            check("T7 the control: the ST went on sending, each header without its bit 0",
                  any(command == CMD_SET_SHARED_VAR and n >= 3 for command, n in lost),
                  ", ".join(f"{n} headers $ABCC after command {command and hex(command)}"
                            for command, n in lost))
        else:
            after = val(0x7F12, 0)
            check("T7 the mark stayed cleared to the end", after and not after & 0x40,
                  f"descriptor 0x{after:08x}" if after is not None else "no report")
    if not args.no_guard:
        for cid, name in ((0x7F02, "send_sync"), (0x7F04, "send_write_sync")):
            d0, sr = val(cid, 0), val(cid, 1, 0)
            z = sr >> 2 & 1
            check(f"T1 {name} returns d0 = 0 with Z set", d0 is not None and (d0 & 0xFFFF) == 0 and z,
                  f"d0={d0 & 0xFFFF:#06x} Z={z}" if d0 is not None else "no report")
        # What each send keeps (CLAUDE.md): send_sync d1-d6, send_write_sync d1-d5 and a4.
        for i, (name, kept) in enumerate((("send_sync", 0x03F), ("send_write_sync", 0x81F))):
            mask = val(0x7F07, i)
            check(f"T2 {name} keeps {regs(kept)}", mask is not None and not mask & kept,
                  f"changes {regs(mask)}" if mask is not None else "no report")
        tests = [(3, 0x7F09, "small (4 B)", 100), (4, 0x7F0B, "big (1 KB)", 10)]
        if args.long:
            tests.append((6, 0x7F1F, "long burst (1 KB)", 3000))
        for t, cid, name, want in tests:
            ticks, fails, n = (val(cid, i) for i in range(3))
            check(f"T{t} {want} {name} commands, none failed",
                  n == want and fails == 0,
                  f"{n} sent, {fails} failed, {ticks * 5} ms, {ticks * 5 / max(n, 1):.1f} ms each"
                  if n is not None else "no report")
        if args.oversize:
            v = val(0x7F0E, 0)
            check("T5 a command after an oversize frame is answered", v == 0,
                  "answered" if v == 0 else "NOT answered" if v is not None else "no report")
    check("the tests finished and the ST is back in the setup menu", done and back,
          f"finished {done}, back {back}")
    check("the RP kept running", rc == 0, f"running {rc == 0}")
    failed = [c for c in checks if not c["ok"]]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    result["checks"] = checks
    report = os.path.join(DEV, "logs", f"st-harness-{args.label}-{time.strftime('%Y%m%d-%H%M%S')}.json")
    with open(report, "w") as f:
        json.dump(result, f, indent=2)
    print(f"report: {report}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
