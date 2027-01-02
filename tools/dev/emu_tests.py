#!/usr/bin/env python3
"""Test this firmware and its setup menu in an emulated Atari, with EmuMD.

    emu_tests.py check                      # only parse the sources, no build
    emu_tests.py build [--jobs 2]           # the plugin, from a copy of rp/src
    emu_tests.py run [--machine st ...]     # the tests
    emu_tests.py selftest                   # the picture check on its own

emu.py has what any app shares, and what EmuMD cannot test. This file is the
app's own: replace its tests with yours, and keep emu.py as it is.

How a run is judged, without trusting its log:
- the picture: every pixel of a screenshot against the framebuffer the
  cartridge serves, both taken from the running emulator;
- a halted CPU: TOS's frame counter must go on after every step;
- settings: what the emulated flash holds after a power cycle;
- the way out: the screen mode, _conterm, a TT's speaker and the Mega STE's
  speed, when TOS gets the machine back, against when it gave it.
What only a person can judge (GEM's desktop, the user firmware's text) is
listed at the end as LOOK, with the screenshot's path. Exit status 1 when a
check fails.
"""
import functools
import os
import re
import sys
import time

from emu import FALCON_MODES, FRCLOCK, MACHINES, Stopped, find_picture, main, read_png

# The screen modes the setup menu draws in, or changes and puts back.
for name, base, monitor, mode in (
        ("tt-mono", "tt", "mono", None),               # 1280x960
        ("falcon-rgb", "falcon", "rgb", 0x012A),       # 640x400 in 16 colours
        ("falcon-true-colour", "falcon", "vga", 0x0114),
        ("falcon-st-medium", "falcon", "vga", 0x0199),
        ("falcon-st-high", "falcon", "vga", 0x0098),
        ("falcon-mono", "falcon", "mono", None)):
    MACHINES[name] = MACHINES[base][:4] + (MACHINES[base][4] + ["--monitor", monitor],)
    if mode:
        FALCON_MODES[name] = mode
# With the MMU, which has TT0: for the guard test. Slower.
for name in ("tt", "falcon"):
    MACHINES[name + "-mmu"] = MACHINES[name][:4] + (MACHINES[name][4] + ["--mmu", "on"],)
FALCON_MODES["falcon-mmu"] = FALCON_MODES["falcon"]
DEFAULT_MACHINES = ["st", "st-512k", "st-mono", "ste", "megaste", "tt", "tt-mono", "falcon",
                    "falcon-rgb", "falcon-true-colour", "falcon-st-medium", "falcon-st-high",
                    "falcon-mono", "tt-mmu", "falcon-mmu"]

# The cartridge window (target/atarist/src/inc/sidecart_layout.s).
SENTINEL = 0xFA2000
SHARED_VARIABLES = 0xFA2010
FRAMEBUFFER = 0xFAE0C0
CMD_BOOT_GEM, CMD_TERMINAL, CMD_START = 2, 3, 4
WIDTH, HEIGHT = 320, 200
SYSBASE = 0x4F2   # TOS: its header's address; the version is the word at 2
COOKIES = 0x5A0   # the cookie jar's address; TOS has one from 1.06 up
OWN_FOLDER = b"/md-microfirmware-template\0"  # aconfig.c's default
OLD = 0x12345     # an odd address, as an earlier program could leave
SHIFTER = 0xFF8260       # an ST's resolution
MEGASTE_SPEED = 0xFF8E21  # bit 0 the cache, bit 1 16 MHz
CONTERM = 0x484   # TOS: bit 3, the shift keys' state with every key; off by default

# (file, old, new, times): addresses in types as wide as this computer's.
PORT = [
    ("aconfig.c", "uint32_t flashAddress = 0;", "uintptr_t flashAddress = 0;", 1),
    ("chandler.c", "static uint32_t memoryRandomTokenAddress",
     "static uintptr_t memoryRandomTokenAddress", 1),
    ("chandler.c", "uint32_t shared_base =", "uintptr_t shared_base =", 1),
    ("display.c", "static uint32_t display", "static uintptr_t display", 3),
    ("display.c", "uint32_t display_get", "uintptr_t display_get", 3),
    ("display.c", "(uint32_t address)", "(uintptr_t address)", 3),
    ("display.c", "display_generateMaskTable(uint32_t memoryAddress)",
     "display_generateMaskTable(uintptr_t memoryAddress)", 1),
    ("include/display.h", "display_generateMaskTable(uint32_t memoryAddress)",
     "display_generateMaskTable(uintptr_t memoryAddress)", 1),
    ("include/display.h", "uint32_t display_get", "uintptr_t display_get", 3),
    # No XIP stream or DMA here: the image goes to RAM through the other copy.
    ("include/memfunc.h", "COPY_FIRMWARE_TO_RAM_DMA(emulROM, emulROM_length); ",
     "COPY_FIRMWARE_TO_RAM_MEMCPY(emulROM, emulROM_length); ", 1),
    # ARM code: the same store, in C.
    ("include/tprotocol.h", """      asm("strh %0, [%1]"
          :
          : "l"(data),
            "l"(&tprotocol_transmission
                     .payload[(tprotocol_transmission.bytes_read / 2)])
          : "memory");""",
     "tprotocol_transmission.payload[tprotocol_transmission.bytes_read / 2] = data;", 1),
]

INI = """; Written by tools/dev/emu_tests.py.
[firmware]
name = Template
template = sidecartridge
uuid = {uuid}
version = {version}
output = build/plugin.mdfw

[sources]
files =
    window.c
    src/*.c
    src/httpc/httpc.c
    src/md5/md5.c
    src/settings/settings.c
    src/u8g2/*.c
exclude =
    src/u8g2/u8g2_d_setup.c
    src/mbedtls_ms_time.c

[compile]
include =
    src
    src/include
    src/settings
    src/u8g2
    src/httpc
    src/md5
defines =
    _DEBUG=0
    RELEASE_TYPE="final"
    PICO_FLASH_ASSUME_CORE0_SAFE=1
    APP_DOWNLOAD_HTTPS=0
cflags = -O2 -include {work}/prefix.h -Werror=pointer-to-int-cast -Werror=int-to-pointer-cast

[wifi]
lwip = {lwip}
apps = http/http_client.c
arch = poll
"""


def framebuffer_rows(data):
    """The 320x200 picture as the ST draws it: main.s swaps each word's bytes."""
    rows = []
    for y in range(HEIGHT):
        line = data[y * 40:y * 40 + 40]
        rows.append("".join("%08d%08d" % (int(bin(line[x + 1])[2:]), int(bin(line[x])[2:]))
                            for x in range(0, 40, 2)).encode())
    return rows


def settled(emulator, before, timeout=30):
    """The framebuffer once it differs from before and has stopped changing,
    or None."""
    end, last = time.time() + timeout, b""
    while time.time() < end:
        data = emulator.peek(FRAMEBUFFER, 8000)
        if data != before and data == last:
            return data
        last = data
        time.sleep(1)
    return None


def framebuffer_shown(emulator, name, timeout):
    """Wait until the ST shows the framebuffer. Returns (place, framebuffer).
    The menu redraws itself now and then, so the framebuffer is read on both
    sides of the screenshot and the two must agree."""
    end = time.time() + timeout
    data = b""
    while time.time() < end:
        data = emulator.peek(FRAMEBUFFER, 8000)
        shot = emulator.screenshot(name)
        if len(set(data)) > 2 and data == emulator.peek(FRAMEBUFFER, 8000):
            place = find_picture(read_png(shot), framebuffer_rows(data))
            if place:
                return place, data
        time.sleep(0.5)
    return None, data


def check_menu(emulator, report, machine, name, timeout):
    """The menu is on the screen. main.s draws it only after the RP has answered
    this boot's hello and machine, so the machine read here is this boot's."""
    _, _, cookie, tos, _ = MACHINES[machine]
    place, data = framebuffer_shown(emulator, name, timeout)
    report.add(place is not None, name + ": the screen shows the framebuffer, pixel by pixel",
               "scale %dx%d at %d,%d" % place if place else "see %s.png" % name)
    hardware = emulator.long(SHARED_VARIABLES)
    version = emulator.long(SHARED_VARIABLES + 4) >> 16
    report.add((hardware, version) == (cookie, tos), name + ": the machine and the TOS arrived",
               "$%08x, $%04x" % (hardware, version))
    report.add(emulator.alive(), name + ": the ST is running")
    return data


STATE = {  # what the menu changes: where it is, its size, and on which machines
    "the resolution": (0x44C, 1, ""),
    "_conterm": (CONTERM, 1, ""),
    "the Mega STE's speed and cache": (MEGASTE_SPEED, 1, "megaste"),
    "the Falcon's line width": (0xFF820E, 4, "falcon"),
    "the Falcon's shifter": (0xFF8266, 2, "falcon"),
    "the Falcon's horizontal timing": (0xFF8282, 14, "falcon"),
    "the Falcon's vertical timing": (0xFF82A2, 12, "falcon"),
    "the Falcon's video control": (0xFF82C0, 4, "falcon")}
SPEAKER_OFF = 0x40  # the YM's port A, on a TT


def port_a(emulator, mark, timeout=20):
    """The YM's port A, which "info ym" printed in the log after mark."""
    end = time.time() + timeout
    while time.time() < end:
        with open(os.path.join(emulator.work, "hatari.log"), errors="replace") as handle:
            found = re.search(r"^%s$.*?^Reg \$0E : \$([0-9A-F]{2})" % mark, handle.read(),
                              re.M | re.S)
        if found:
            return int(found.group(1), 16)
        time.sleep(0.1)
    raise Stopped("no YM registers in the log")


def state_when(emulator, machine, code, name, first=()):
    """Asks for the machine's state the next time the CPU gets to code, after the
    debugger commands in first. Call what it returns for the state, and the
    address on top of the stack."""
    name = "%s%d" % (name, emulator.breakpoints)  # never an earlier state's files
    files = {what: (os.path.join(emulator.work, "%s-%x.bin" % (name, address)), address, size)
             for what, (address, size, only) in STATE.items() if machine.startswith(only)}
    stack = os.path.join(emulator.work, name + "-stack.bin")
    emulator.debug_when(code, list(first) + ["echo MARK_%s\\n" % name, "info ym"] + [
        "savebin %s $%x %d" % found for found in files.values()] + ["savebin %s a7 4" % stack])

    def read(path, size, timeout):
        with open(emulator.result(path, size, timeout), "rb") as handle:
            return handle.read()

    def state(timeout):
        top = int.from_bytes(read(stack, 4, timeout), "big")
        found = {what: read(path, size, 20).hex() for what, (path, _, size) in files.items()}
        found["the speaker's bit"] = port_a(emulator, "MARK_" + name) & SPEAKER_OFF
        return found, top
    return state


def state_at_start(emulator, machine, first=()):
    """The state the cartridge finds after the next reset."""
    return state_when(emulator, machine, emulator.long(0xFA0008), "start", first)


def typed(emulator, report, text, name):
    """Types a command. Its letters must appear, Enter must change the screen
    again, and the ST must show the result. What it says is for a person."""
    before = settled(emulator, None)
    emulator.type(text)
    echoed = settled(emulator, before)
    emulator.type("\n")
    answered = settled(emulator, echoed) if echoed else None
    place, _ = framebuffer_shown(emulator, name, 30)
    report.add(bool(echoed and answered and place), "%r: the keys and the answer are shown" % text,
               "" if echoed else "the keys did not arrive")
    report.look.append(os.path.join(emulator.work, name + ".png"))


def settings_in_flash(emulator):
    """The app settings' area, as the last power cycle left it."""
    with open(emulator.flash, "rb") as handle:
        handle.seek(0x1E0000)
        return handle.read(120 * 1024)


def test_menu(emulator, report, machine, boot):
    """Keys, settings kept and erased, resets, and the exit to GEM."""
    check_menu(emulator, report, machine, "menu", boot)
    typed(emulator, report, "h", "help")
    typed(emulator, report, "s", "settings")

    typed(emulator, report, "put_str FOLDER /emutest", "put")
    typed(emulator, report, "save", "save")
    emulator.send("hatari-shortcut coldreset")
    time.sleep(2)
    check_menu(emulator, report, machine, "cold-reset", boot)
    report.add(b"/emutest\0" in settings_in_flash(emulator), "a saved setting is in flash")

    # Apps in development share the UUID and the settings: to this firmware that
    # is another app's folder, and it must use its own.
    card = os.path.join(emulator.work, "sd")
    report.add(not os.listdir(card), "it creates no folder on the card, its own or the other's",
               " ".join(os.listdir(card)))
    typed(emulator, report, "save", "own-folder")
    emulator.send("hatari-shortcut coldreset")
    time.sleep(2)
    check_menu(emulator, report, machine, "own-folder-reset", boot)
    area = settings_in_flash(emulator)
    report.add(b"/emutest\0" not in area and OWN_FOLDER in area, "and saves its own")

    # erase must leave the defaults behind it: a save right after it stored
    # nothing when it left none.
    typed(emulator, report, "erase", "erase")
    typed(emulator, report, "save", "erase-save")
    emulator.send("hatari-shortcut coldreset")
    time.sleep(2)
    check_menu(emulator, report, machine, "after-erase", boot)
    area = settings_in_flash(emulator)
    report.add(b"/emutest\0" not in area and OWN_FOLDER in area,
               "after erase and save, flash holds the defaults")

    # Letters typed before a reset must be gone after it: the same menu again.
    time.sleep(5)
    clean = settled(emulator, None)
    emulator.type("abc")
    report.add(settled(emulator, clean) is not None, "letters typed before the reset are shown")
    start = state_at_start(emulator, machine)
    emulator.send("hatari-shortcut warmreset")
    end = time.time() + boot
    while emulator.peek(FRAMEBUFFER, 8000) != clean and time.time() < end:
        time.sleep(1)
    report.add(emulator.peek(FRAMEBUFFER, 8000) == clean, "the reset drops them")
    check_menu(emulator, report, machine, "warm-reset", boot)
    leave(emulator, report, machine, "e", "gem", CMD_BOOT_GEM, start)


def test_firmware(emulator, report, machine, boot):
    check_menu(emulator, report, machine, "menu", boot)
    start = state_at_start(emulator, machine)
    emulator.send("hatari-shortcut coldreset")
    time.sleep(2)
    check_menu(emulator, report, machine, "again", boot)
    leave(emulator, report, machine, "f", "firmware", CMD_START, start)


def test_startup(emulator, report, machine, boot):
    """SYSBASE must be set by the time the cartridge's first code runs: the
    version there says whether the cookie jar can be trusted. Hatari starts with
    clean memory, so the warm reset finds a wrong address there and an odd one in
    COOKIES. SYSBASE's is even: the menu, still running, reads the version there."""
    tos = MACHINES[machine][3]
    check_menu(emulator, report, machine, "menu", boot)
    entry = emulator.long(0xFA0008) & 0xFFFFFF  # CA_INIT: pre_auto
    for reset in ("coldreset", "warmreset"):
        if reset == "warmreset":
            emulator.poke(SYSBASE, (OLD + 1).to_bytes(4, "big"))
            emulator.poke(COOKIES, OLD.to_bytes(4, "big"))
        path = emulator.peek_when(entry, SYSBASE, 4)
        emulator.send("hatari-shortcut " + reset)
        with open(emulator.result(path, 4, boot), "rb") as handle:
            header = int.from_bytes(handle.read(), "big")
        version = int.from_bytes(emulator.peek(header + 2, 2), "big")
        report.add(header not in (0, OLD + 1) and version == tos,
                   reset + ": the TOS header is known at the start",
                   "$%x, version $%04x" % (header, version))
        check_menu(emulator, report, machine, reset, boot)


def test_st_medium(emulator, report, machine, boot):
    """The menu starts in ST medium: it must draw in ST low and put medium back.
    TOS always starts an ST in low, so the mode is set when the cartridge's
    first code runs."""
    if MACHINES[machine][3] >= 0x0300 or "mono" in machine:
        print("  not for a TT, a Falcon or a mono monitor: nothing to test")
        return
    check_menu(emulator, report, machine, "menu", boot)
    start = state_at_start(emulator, machine, ["w b $%x 1" % SHIFTER, "w b $44c 1"])
    emulator.send("hatari-shortcut coldreset")
    time.sleep(2)
    check_menu(emulator, report, machine, "from-medium", boot)
    report.add(emulator.peek(SHIFTER, 1)[0] & 3 == 0, "the menu is in ST low")
    before, tos = start(20)
    report.add(before["the resolution"] == "01", "it started in ST medium",
               "or this proves nothing")
    shifter = emulator.peek_when(tos, SHIFTER, 1)
    after = state_when(emulator, machine, tos, "left")
    emulator.type("e\n")
    with open(emulator.result(shifter, 1, 60), "rb") as handle:
        report.add(handle.read()[0] & 3 == 1, "TOS gets back ST medium, in the shifter")
    report.add(after(60)[0] == before, "TOS gets back the rest", str(after(60)[0]))


def test_reset(emulator, report, machine, boot):
    """[X] asks before it leaves for Booster, and resets the ST on a yes. EmuMD
    stops the firmware there, as it has no Booster, so this ends at the ST's
    reset: the TT's speaker must be back by then."""
    check_menu(emulator, report, machine, "menu", boot)
    start = state_at_start(emulator, machine)
    emulator.send("hatari-shortcut coldreset")
    time.sleep(2)
    check_menu(emulator, report, machine, "again", boot)
    before, _ = start(20)

    def typed(text="", held=None):
        """The framebuffer after the text, or after a key held until it repeats."""
        emulator.type(text)
        if held:
            emulator.send("hatari-event keydown 0x%02x" % held)
            emulated_sleep(emulator, 2)
            emulator.send("hatari-event keyup 0x%02x" % held)
        time.sleep(1.5)
        return emulator.peek(FRAMEBUFFER, 8000)
    menu = typed()
    asked = typed("x\n")
    place, _ = framebuffer_shown(emulator, "asked", 20)
    frame = [framebuffer_rows(asked)[row][40:280] for row in (56, 103)]  # its dotted lines
    report.add(frame == [b"10" * 119 + b"11", b"10" * 120] and place is not None,
               "'x': the question is on the screen", "" if place else "see asked.png")
    report.look.append(os.path.join(emulator.work, "asked.png"))
    report.add(typed("\n") == asked and typed("\ne\n") == asked
               and emulator.long(SENTINEL) == 0, "Return and other keys do not answer it")
    for name, text, held in (("Esc, held down", "", 0x01), ("n, held down", "", 0x31),
                             ("N", "N", None)):
        report.add(typed(text, held) == menu and emulator.long(SENTINEL) == 0,
                   "%s: the menu is back" % name)
        report.add(typed("x\n") == asked, "'x': it asks again")
    emulator.send("hatari-shortcut warmreset")
    time.sleep(2)
    check_menu(emulator, report, machine, "reset-while-asked", boot)
    end = time.time() + 20
    while emulator.peek(FRAMEBUFFER, 8000) != menu and time.time() < end:
        time.sleep(0.5)
    report.add(typed() == menu, "a reset closes the question, and the menu is back")
    report.add(typed("x\n") == asked, "'x': it asks again")
    after = state_when(emulator, machine, emulator.long(4), "reset")
    emulator.type("y")
    report.add(after(60)[0]["the speaker's bit"] == before["the speaker's bit"],
               "'y': the ST resets, with the speaker's bit as it was")


def test_megaste_cache(emulator, report, machine, boot):
    """At 16 MHz with the cache on, as many Mega STEs are used: the menu must
    turn the cache off, keep the speed, and give both back. Hatari clears them at
    a reset, so they are set when the cartridge's first code runs."""
    if not machine.startswith("megaste"):
        print("  only a Mega STE has the cache: nothing to test")
        return
    check_menu(emulator, report, machine, "menu", boot)
    for key, name, sentinel in (("f", "firmware", CMD_START), ("e", "gem", CMD_BOOT_GEM)):
        start = state_at_start(emulator, machine, ["w b $%x 3" % MEGASTE_SPEED])
        emulator.send("hatari-shortcut coldreset")
        time.sleep(2)
        check_menu(emulator, report, machine, name + "-menu", boot)
        speed = emulator.peek(MEGASTE_SPEED, 1)[0]
        report.add(speed & 3 == 2, "%r: 16 MHz without the cache in the menu" % key,
                   "$%02x" % speed)
        report.add(start(20)[0]["the Mega STE's speed and cache"] == "03",
                   "%r: they were on at the start" % key, "or this proves nothing")
        typed(emulator, report, "h", name + "-help")
        leave(emulator, report, machine, key, name, sentinel, start)


OLD_JARS = {  # what an earlier program left: where COOKIES points, and what is there
    "no-mch": (0x50000, b"_CPU" + bytes(12)),
    "megaste": (0x50000, b"_MCH\0\1\0\x10" + bytes(8)),
    "rubbish": (0x50000, b"\xa5" * 4096),
    "odd": (0x50001, b"\xa5" * 4096)}


def test_cookies(case, emulator, report, machine, boot):
    """A TOS with no cookie jar leaves in COOKIES what an earlier program put
    there, and a reset keeps it: the menu must come up whatever that is. One
    case a run: a crash can halt the CPU, and Hatari ends."""
    if MACHINES[machine][3] >= 0x0106:
        print("  this TOS has a cookie jar: nothing to test")
        return
    pointer, jar = OLD_JARS[case]
    at = pointer & ~1
    check_menu(emulator, report, machine, "menu", boot)
    emulator.poke(at, jar)
    emulator.poke(COOKIES, pointer.to_bytes(4, "big"))
    emulator.send("hatari-shortcut warmreset")
    time.sleep(2)
    check_menu(emulator, report, machine, "after-the-reset", boot)
    report.add(emulator.long(COOKIES) == pointer and emulator.peek(at, len(jar)) == jar,
               "the old jar was still there after the reset", "or this proves nothing")


# cartridge_guard, from the TT0 it loads to its jsr: what runs the send.
GUARD = bytes.fromhex("2f3c00008614" "f0170800" "588f")
JSR_A0 = bytes.fromhex("4e90")


def test_guard(emulator, report, machine, boot):
    """Each send turns the caching of the cartridge off on a 68030, and only
    there: no other processor has TT0. The emulator does not lose bit 0 as a
    Falcon can, so this shows that the guard runs and what it leaves, no more."""
    if machine.startswith(("tt", "falcon")) and not machine.endswith("-mmu"):
        print("  TT0 needs the MMU: use %s-mmu" % machine.split("-")[0])
        return
    check_menu(emulator, report, machine, "menu", boot)
    # The registers before any send: at the cartridge's first instruction.
    emulator.debug_when(emulator.long(0xFA0008), ["r"])
    emulator.send("hatari-shortcut coldreset")
    time.sleep(2)
    check_menu(emulator, report, machine, "again", boot)
    ram = emulator.peek(0, 0x400000)
    at = ram.find(GUARD)
    if not report.add(at > 0 and ram.find(GUARD, at + 1) < 0, "the menu's copy of the guard is found",
                      "$%x" % at):
        return
    send = at + ram[at:at + 64].index(JSR_A0)
    cookies = emulator.long(COOKIES) if MACHINES[machine][3] >= 0x0106 else 0
    cpu = ram.find(b"_CPU", cookies, cookies + 256) + 4 if cookies else 0

    def caller_tt0(key):
        """TT0 as the guard keeps it while key is sent, or None: no guard. The
        registers during the send go to hatari.log."""
        before = settled(emulator, None)
        path = os.path.join(emulator.work, "tt0-%s.bin" % key)
        emulator.debug_when(send, ["r", "savebin %s a7 4" % path])
        emulator.type(key)
        report.add(settled(emulator, before) is not None, "%r arrives" % key)
        if not os.path.exists(path):
            return None
        with open(path, "rb") as handle:
            return handle.read()

    if not machine.startswith(("tt", "falcon")):
        report.add(caller_tt0("a") is None, "no 68030: the guard does nothing")
        return
    first, second = caller_tt0("a"), caller_tt0("b")
    report.add(first is not None and second is not None, "a 68030: the guard runs the send")
    with open(os.path.join(emulator.work, "hatari.log"), errors="replace") as handle:
        found = re.findall(r"^TT0: ([0-9A-F]{8})", handle.read(), re.M)
    start, during = bytes.fromhex(found[0]) if found else None, found[1:]
    report.add(during == ["00008614"] * 2, "TT0 is the guard's during a send", ", ".join(during))
    report.add(start not in (None, bytes(4), GUARD[2:6]) and first == second == start,
               "TT0 is TOS's before and after a send",
               ", ".join(value.hex() if value else "none" for value in (start, first, second)))
    emulator.poke(cpu, (60).to_bytes(4, "big"))
    report.add(caller_tt0("c") is None, "_CPU says 68060: the guard does nothing")


def emulated_sleep(emulator, seconds):
    """Waits for seconds of the emulated machine, by TOS's frame counter: a hot
    or busy computer can take far longer than that. Ends when the counter stops."""
    end = emulator.long(FRCLOCK) + seconds * 60
    while emulator.long(FRCLOCK) < end and emulator.alive():
        time.sleep(0.5)


def leave(emulator, report, machine, key, name, sentinel, start):
    """Leaves the menu with key. What comes next is for a person to judge."""
    before, tos = start(20)
    if machine.startswith("tt"):
        emulator.send("hatari-debug echo MARK_menu\\n")
        emulator.send("hatari-debug info ym")
        report.add(port_a(emulator, "MARK_menu") & SPEAKER_OFF,
                   "the TT's speaker is off in the menu")
    left = state_when(emulator, machine, tos, "left")
    emulator.type(key + "\n")
    time.sleep(1)
    got = emulator.long(SENTINEL)
    report.add(got == sentinel, "%r: the cartridge tells the ST" % key, "sentinel %d" % got)
    first = emulator.screenshot(name + "-first")
    if machine.startswith(("tt", "falcon")):
        emulated_sleep(emulator, 20)
        emulator.type(" ")  # TOS 3 and 4 wait for the hard disk, until a key
        emulated_sleep(emulator, 40)  # and then look for other drives
    else:
        emulated_sleep(emulator, 100)  # an ST's menu stayed for up to 81
    shot = emulator.screenshot(name)
    gone = find_picture(read_png(shot), framebuffer_rows(
        emulator.peek(FRAMEBUFFER, 8000))) is None
    report.add(gone, "%r: the menu is gone" % key)
    report.add(emulator.alive(), "%r: the ST is running" % key)
    after, _ = left(60)
    for what, value in before.items():
        report.add(after[what] == value, "%r: TOS gets back %s" % (key, what),
                   "%s, was %s" % (after[what], value))
    report.look += [first, shot]


TESTS = {"menu": test_menu, "firmware": test_firmware,
         "startup": test_startup, "megaste-cache": test_megaste_cache,
         "st-medium": test_st_medium, "reset": test_reset, "guard": test_guard}
TESTS.update(("cookies-" + case, functools.partial(test_cookies, case)) for case in OLD_JARS)


if __name__ == "__main__":
    sys.exit(main(__doc__.split("\n\n")[0], PORT, INI, TESTS, DEFAULT_MACHINES))
