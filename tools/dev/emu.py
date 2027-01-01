"""Run a microfirmware in an emulated Atari, with EmuMD: the part any app shares.

EmuMD (https://github.com/neilrackett/emumd), by Neil Rackett
(https://neilrackett.com/atarist), builds the firmware's own C code for this
computer and runs it in EmuMD's fork of Hatari, which boots the real cartridge
image. Keep this credit wherever this file goes.

EmuMD has no PIO, DMA, XIP stream or RP2040 memory map and times nothing:
the bus, the capture ring and sign-off stay on the hardware.

Nothing here knows the app. Its tests, its mdfw.ini and the changes its sources
need are in emu_tests.py, which calls main().

EMUMD names an EmuMD checkout (default: emu/emumd here) and EMUMD_HATARI its
Hatari. TOS_DIR names the folder with your TOS images, called as in MACHINES.
EMU_PLUGIN runs a plugin kept from an earlier build, to compare two.

The firmware keeps addresses in 32 bits, and here they have 64: `build` works
on a copy of rp/src with those types widened, and stops if a change no longer
matches the source.
"""
import argparse
import importlib.machinery
import importlib.util
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
WORK = os.path.join(HERE, "builds", "emu")
LOGS = os.path.join(HERE, "logs", "emu")
PLUGIN = os.environ.get("EMU_PLUGIN", os.path.join(WORK, "build", "plugin.mdfw"))
EMUMD = os.environ.get("EMUMD", os.path.join(REPO, "emu", "emumd"))
MDFW = os.path.join(EMUMD, "tools", "mdfw")
TOS_DIR = os.environ.get("TOS_DIR", "")
UUID = "44444444-4444-4444-8444-444444444444"

# name: TOS image, Hatari machine, _MCH cookie, TOS version, Hatari options.
# An app can add its own. The options come last, so they win over the 4 MB and
# the rest of what Emulator passes.
# --fast-boot off where mdfw's fast boot would skip TOS's own memory test.
SLOW = ["--fast-boot", "off"]
MACHINES = {
    "st": ("tos104us.img", "st", 0x00000000, 0x0104, []),
    "st-512k": ("tos104us.img", "st", 0x00000000, 0x0104, ["--memsize", "0"]),
    "st-mono": ("tos104us.img", "st", 0x00000000, 0x0104, ["--monitor", "mono"]),
    "ste": ("TOS v1.62 (1990)(Atari Corp)(STE)(US)[b].img", "ste",
            0x00010000, 0x0162, []),
    "megaste": ("TOS v2.06 (1991)(Atari Corp)(Mega-STE)(US).img", "megaste",
                0x00010010, 0x0206, SLOW),
    # Only for an app whose screen code supports them. A TT needs its 32-bit
    # addresses: with 24, TOS 3.06's memory test can halt.
    "tt": ("TOS v3.06 (1991)(Atari Corp)(UK)(TT).img", "tt",
           0x00020000, 0x0306, SLOW + ["--addr24", "off"]),
    "falcon": ("TOS v4.04 (19xx)(Atari Corp)(Falcon).img", "falcon",
               0x00030000, 0x0404, SLOW + ["--monitor", "vga", "--dsp", "dummy"]),
    # EmuTOS: one image for them all, which says 2.06 on each.
    "st-emutos": ("etos512us-1.4.img", "st", 0x00000000, 0x0206, []),
    "ste-emutos": ("etos512us-1.4.img", "ste", 0x00010000, 0x0206, []),
    "megaste-emutos": ("etos512us-1.4.img", "megaste", 0x00010010, 0x0206, SLOW),
}
# The video mode (XBIOS VsetMode) a Falcon starts in: its NVRAM has it.
FALCON_MODES = {"falcon": 0x001A}  # VGA, 640x480 in 16 colours

FRCLOCK = 0x466   # TOS: frames since power-on

# ---------------------------------------------------------------- the build

SYMBOL_CAST = re.compile(r"\((?:unsigned int|uint32_t)\)\s*&(_\w+)")

PREFIX = """/* Written by tools/dev/emu.py; included ahead of every source. */
#include "reset.h" /* EmuMD's stand-in: no ARM code */
#include <stdint.h>
#include <sys/types.h>
typedef uint32_t ulong; /* as newlib has it */
"""

# Hatari's debugger reads a stale copy of the cartridge, so the plugin itself
# writes the window out, as the ST reads it, whenever FILE.ask appears.
WINDOW = """/* Written by tools/dev/emu.py. */
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
static void *serve(void *path) {
  char ask[1024], part[1024];
  snprintf(ask, sizeof(ask), "%s.ask", (const char *)path);
  snprintf(part, sizeof(part), "%s.part", (const char *)path);
  for (;; usleep(10000)) {
    if (access(ask, F_OK) != 0) continue;
    const volatile uint16_t *words =
        (const volatile uint16_t *)&__rom_in_ram_start__;
    FILE *f = fopen(part, "wb");
    if (f == NULL) continue;
    for (int i = 0; i < 0x8000; i++) {
      const uint16_t word = words[i];
      fputc(word >> 8, f);
      fputc(word & 0xFF, f);
    }
    fclose(f);
    unlink(ask);
    rename(part, path);
  }
  return NULL;
}
/* EmuMD has the template's older SELECT calls, not this one: never pressed. An
 * app that needs the button defines its own. */
__attribute__((weak)) void select_poll(void) {}
__attribute__((constructor)) static void start(void) {
  pthread_t thread;
  char *path = getenv("EMU_TESTS_WINDOW");
  if (path != NULL) pthread_create(&thread, NULL, serve, path);
}
"""


def prepare(port, ini_text):
    """A copy of rp/src with its addresses widened, and its mdfw.ini."""
    src = os.path.join(WORK, "src")
    shutil.rmtree(src, ignore_errors=True)
    shutil.copytree(os.path.join(REPO, "rp", "src"), src)
    for name, old, new, times in port:
        path = os.path.join(src, name)
        with open(path) as handle:
            text = handle.read()
        if text.count(old) != times:
            sys.exit("PORT no longer matches %s: %r is there %d times, not %d"
                     % (name, old, text.count(old), times))
        with open(path, "w") as handle:
            handle.write(text.replace(old, new))
    for folder, _, files in os.walk(src):
        if "u8g2" in folder:
            continue
        for name in files:
            if name.endswith((".c", ".h")):
                path = os.path.join(folder, name)
                with open(path) as handle:
                    text = handle.read()
                wide = SYMBOL_CAST.sub(r"(uintptr_t)&\1", text)
                if wide != text:
                    with open(path, "w") as handle:
                        handle.write(wide)
    with open(os.path.join(REPO, "version.txt")) as handle:
        version = handle.read().strip()
    with open(os.path.join(WORK, "prefix.h"), "w") as handle:
        handle.write(PREFIX)
    with open(os.path.join(WORK, "window.c"), "w") as handle:
        handle.write(WINDOW)
    ini = os.path.join(WORK, "mdfw.ini")
    with open(ini, "w") as handle:
        handle.write(ini_text.format(uuid=UUID, version=version, work=WORK, repo=REPO,
                                     lwip=os.path.join(REPO, "pico-sdk", "lib", "lwip")))
    return ini


def need_emumd():
    if not os.path.exists(MDFW):
        sys.exit("no EmuMD at %s: git submodule update --init --checkout emu/emumd" % EMUMD)


def check(port, ini_text):
    """Parse every source with the build's own flags, one at a time."""
    need_emumd()
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader("mdfw", MDFW)
    mdfw = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("mdfw", loader))
    loader.exec_module(mdfw)
    project = mdfw.Project(prepare(port, ini_text))
    project.lwip_dir = project.lwip
    flags = mdfw.compile_flags(project)
    sources = [s for s in project.sources if "/u8g2/" not in s]
    bad = 0
    for source in sources:
        result = subprocess.run(
            mdfw.compiler(False) + mdfw.std_flags(project, source) + flags
            + ["-fsyntax-only", source], capture_output=True, text=True)
        if result.returncode:
            bad += 1
            errors = [l for l in result.stderr.splitlines() if "error:" in l]
            print("FAIL %s" % os.path.relpath(source, WORK))
            for line in errors[:6]:
                print("     " + line.replace(WORK + "/", ""))
    print("%d sources, %d do not parse" % (len(sources), bad))
    return 1 if bad else 0


def build(port, ini_text, jobs):
    need_emumd()
    image = os.path.join(REPO, "rp", "src", "include", "target_firmware.h")
    for folder, _, files in os.walk(os.path.join(REPO, "target", "atarist", "src")):
        for name in files:
            # A minute more: a fresh clone writes them all at about the same time.
            if os.path.getmtime(os.path.join(folder, name)) > os.path.getmtime(image) + 60:
                print("WARNING: %s is newer than the cartridge image: build target/atarist, "
                      "or the old image is tested" % name)
    return subprocess.run([sys.executable, MDFW, "build", "-f", prepare(port, ini_text),
                           "-j", str(jobs)], cwd=WORK).returncode


# -------------------------------------------------------------- the picture

def read_png(path):
    """A PNG's rows, each pixel its three bytes of red, green and blue."""
    with open(path, "rb") as handle:
        data = handle.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG: " + path)
    at, packed, palette = 8, b"", b""
    width = height = depth = kind = 0
    while at < len(data):
        size, tag = struct.unpack(">I4s", data[at:at + 8])
        body = data[at + 8:at + 8 + size]
        if tag == b"IHDR":
            width, height, depth, kind, _, _, lace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or lace or kind not in (0, 2, 3, 6):
                raise ValueError("PNG of an unexpected kind: " + path)
        elif tag == b"PLTE":
            palette = body
        elif tag == b"IDAT":
            packed += body
        at += size + 12
    channels = {0: 1, 2: 3, 3: 1, 6: 4}[kind]
    raw, stride = zlib.decompress(packed), width * channels
    rows, before = [], bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        how, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        for i in range(stride if how else 0):
            left = line[i - channels] if i >= channels else 0
            up = before[i]
            corner = before[i - channels] if i >= channels else 0
            if how == 1:
                guess = left
            elif how == 2:
                guess = up
            elif how == 3:
                guess = (left + up) >> 1
            else:
                p = left + up - corner
                a, b, c = abs(p - left), abs(p - up), abs(p - corner)
                guess = left if a <= b and a <= c else up if b <= c else corner
            line[i] = (line[i] + guess) & 255
        before = line
        if kind == 3:
            line = b"".join(palette[v * 3:v * 3 + 3] for v in line)
        elif kind == 0:
            line = b"".join(bytes([v]) * 3 for v in line)
        elif kind == 6:
            line = b"".join(line[i:i + 3] for i in range(0, stride, 4))
        rows.append(bytes(line))
    return rows


def dark_rows(rows):
    """read_png's rows with one byte for each pixel: b"1" dark, b"0" light."""
    return [bytes(48 + (r + g + b < 384) for r, g, b in zip(row[::3], row[1::3], row[2::3]))
            for row in rows]


def find_picture(screen, picture):
    """Where a one-plane picture is on a screen from read_png, dark on light or
    light on dark: (x scale, y scale, x, y), or None. Its rows are like
    dark_rows'."""
    screen = dark_rows(screen)
    swap = bytes.maketrans(b"01", b"10")
    return (find_pixels(screen, picture)
            or find_pixels(screen, [row.translate(swap) for row in picture]))


def find_pixels(screen, picture, size=1):
    """(x scale, y scale, x, y) where every pixel of picture is on screen, or
    None. Both are rows of pixels of size bytes: for a picture in colour, give
    read_png's rows as they are, yours in RGB too, and size 3."""
    width, height = len(picture[0]) // size, len(picture)
    busiest = max(range(height), key=lambda y: sum(
        picture[y][i:i + size] != picture[y][i + size:i + size * 2]
        for i in range(0, (width - 1) * size, size)))
    for across, down in ((1, 1), (2, 2), (2, 1), (1, 2), (4, 4), (3, 3)):
        if width * across > len(screen[0]) // size or height * down > len(screen):
            continue
        wide = [b"".join(row[i:i + size] * across for i in range(0, len(row), size))
                if across > 1 else row for row in picture]
        for y in range(len(screen) - height * down + 1):
            row = screen[y + busiest * down]
            x = row.find(wide[busiest])
            while x >= 0:
                if x % size == 0 and all(
                        screen[y + line * down + copy].startswith(wide[line], x)
                        for line in range(height) for copy in range(down)):
                    return across, down, x // size, y
                x = row.find(wide[busiest], x + 1)
    return None


def selftest():
    """The picture check on pictures whose answer is known."""
    import random
    chance = random.Random(1)
    white, black = b"\xff" * 3, b"\0" * 3
    mono = [bytes(chance.choice(b"01") for _ in range(320)) for _ in range(200)]
    colours = [bytes(chance.randrange(16) * 17 for _ in range(3)) for _ in range(16)]
    inks = [[chance.randrange(16) for _ in range(320)] for _ in range(200)]

    def paint(palette):
        return [b"".join(palette[ink] for ink in row) for row in inks]

    def shown(picture, across, down, left, top, spoil=False):
        """What read_png makes of a screen with the picture in white borders."""
        rows = []
        for row in picture:
            row = b"".join(row[i:i + 3] * across for i in range(0, len(row), 3))
            rows += [white * left + row + white * left] * down
        border = [white * (len(rows[0]) // 3)] * top
        rows = border + rows + border
        if spoil:
            row = bytearray(rows[top + 90 * down])
            at = (left + 100) * 3
            row[at:at + 3] = bytes(255 - v for v in row[at:at + 3])
            rows[top + 90 * down] = bytes(row)

        def chunk(tag, body):
            return (struct.pack(">I", len(body)) + tag + body
                    + struct.pack(">I", zlib.crc32(tag + body)))
        path = os.path.join(LOGS, "selftest.png")
        with open(path, "wb") as handle:
            handle.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(
                ">IIBBBBB", len(rows[0]) // 3, len(rows), 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + row for row in rows)))
                + chunk(b"IEND", b""))
        rows = read_png(path)
        os.remove(path)
        return rows

    os.makedirs(LOGS, exist_ok=True)
    ink = {48: white, 49: black}
    paper = [b"".join(ink[v] for v in row) for row in mono]
    negative = [b"".join(ink[97 - v] for v in row) for row in mono]
    # ST medium drawn as ST low: each 16 pixels twice, side by side.
    garbled = [b"".join(row[x:x + 48] * 2 for x in range(0, 960, 48)) for row in paper]
    colour, place = paint(colours), (2, 2, 96, 58)
    swapped = paint(colours[:3] + [colours[4], colours[3]] + colours[5:])
    bad = 0
    for name, got, want in (
            ("plain", find_picture(shown(paper, 1, 1, 0, 0), mono), (1, 1, 0, 0)),
            ("zoomed, with borders", find_picture(shown(paper, *place), mono), place),
            ("light on dark", find_picture(shown(negative, *place), mono), place),
            ("TT mono", find_picture(shown(paper, 4, 4, 0, 80), mono), (4, 4, 0, 80)),
            ("one wrong pixel", find_picture(shown(paper, *place, spoil=True), mono), None),
            ("a garbled picture", find_picture(shown(garbled, 1, 2, 0, 0), mono), None),
            ("colour", find_pixels(shown(colour, *place), colour, 3), place),
            ("colour, one wrong pixel",
             find_pixels(shown(colour, *place, spoil=True), colour, 3), None),
            ("colour, two palette entries swapped",
             find_pixels(shown(swapped, *place), colour, 3), None)):
        print("%s %s" % ("PASS" if got == want else "FAIL", name))
        bad += got != want
    return 1 if bad else 0


# ------------------------------------------------------------ the emulator

SHIFT = 0x2A
SCANCODES = {"\n": 0x1C, " ": 0x39, "-": 0x0C, "/": 0x35}
for first, keys in ((0x02, "1234567890"), (0x10, "qwertyuiop"),
                    (0x1E, "asdfghjkl"), (0x2C, "zxcvbnm")):
    SCANCODES.update((key, first + i) for i, key in enumerate(keys))


class Stopped(Exception):
    """The emulated ST, or Hatari, no longer answers."""


def falcon_nvram(mode):
    """A Falcon's 50 bytes of NVRAM: English, and the video mode."""
    data = bytearray(50)
    data[8:17] = bytes((17, 46, 32, 1, 255, 0, mode >> 8, mode & 0xFF, 135))
    total = sum(data[:48]) & 0xFF
    data[48], data[49] = ~total & 0xFF, total
    return bytes(data)


class Emulator:
    """One run: its own HOME, card, flash and command fifo in work."""

    def __init__(self, machine, work):
        image, hatari_machine, _, _, options = MACHINES[machine]
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(os.path.join(work, "home"))
        os.makedirs(os.path.join(work, "sd"))
        if machine in FALCON_MODES:
            with open(os.path.join(work, "home", "hatari.nvram"), "wb") as handle:
                handle.write(falcon_nvram(FALCON_MODES[machine]))
        self.work = work
        self.flash = os.path.join(work, "flash.bin")
        self.fifo = os.path.join(work, "cmd.fifo")
        self.window = os.path.join(work, "window.bin")
        self.peeks = self.breakpoints = 0
        command = [
            sys.executable, MDFW, "run", PLUGIN, "--headless",
            "--frames", "100000000",
            "--tos", os.path.join(TOS_DIR, image), "--machine", hatari_machine,
            "--sd", os.path.join(work, "sd"), "-O", "flash=" + self.flash,
            "--log", os.path.join(work, "hatari.log"), "--",
            "--memsize", "4", "--cmd-fifo", self.fifo] + options
        self.output = open(os.path.join(work, "mdfw.out"), "w")
        # Its own session, so that stopping it stops Hatari as well; cwd has
        # no mdfw.ini for mdfw to read.
        self.process = subprocess.Popen(
            command, cwd=work, env=dict(
                os.environ, HOME=os.path.join(work, "home"), EMU_TESTS_WINDOW=self.window),
            stdout=self.output, stderr=subprocess.STDOUT, start_new_session=True)

    def close(self):
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.process.wait()
        self.output.close()

    def send(self, line, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            if self.process.poll() is not None:
                raise Stopped("Hatari ended, status %d" % self.process.returncode)
            try:
                pipe = os.open(self.fifo, os.O_WRONLY | os.O_NONBLOCK)
            except OSError:  # not made yet, or nobody reads it yet
                time.sleep(0.1)
                continue
            try:
                os.write(pipe, (line + "\n").encode())
            finally:
                os.close(pipe)
            time.sleep(0.05)  # Hatari takes one command per read
            return
        raise Stopped("Hatari does not open its command fifo")

    def result(self, path, size, timeout=20):
        end = time.time() + timeout
        last = -1
        while time.time() < end:
            now = os.path.getsize(path) if os.path.exists(path) else -1
            if now >= size and now == last:
                return path
            last = now
            time.sleep(0.05)
        raise Stopped("Hatari does not answer")

    def peek(self, address, size):
        """Memory as the ST reads it: the cartridge's window, or the ST's RAM."""
        if 0xFA0000 <= address < 0xFB0000:
            return self.cartridge()[address - 0xFA0000:][:size]
        self.peeks += 1
        path = os.path.join(self.work, "peek%d.bin" % self.peeks)
        self.send("hatari-debug savebin %s $%x %d" % (path, address, size))
        with open(self.result(path, size), "rb") as handle:
            data = handle.read()
        os.remove(path)
        return data

    def cartridge(self, timeout=20):
        if os.path.exists(self.window):
            os.remove(self.window)
        open(self.window + ".ask", "w").close()
        end = time.time() + timeout
        while time.time() < end and self.process.poll() is None:
            if os.path.exists(self.window):
                with open(self.window, "rb") as handle:
                    return handle.read()
            time.sleep(0.02)
        raise Stopped("the firmware's window cannot be read")

    def poke(self, address, data):
        """Writes the ST's RAM, as a debugger would, and makes sure of it. Not for
        an address that the ST's code changes at once: reading it back fails."""
        path = os.path.join(self.work, "poke.bin")
        with open(path, "wb") as handle:
            handle.write(data)
        self.send("hatari-debug loadbin %s $%x" % (path, address))
        if self.peek(address, len(data)) != data:
            raise Stopped("the ST's memory does not take a write at $%x" % address)

    def peek_when(self, code, address, size):
        """What is at address, in RAM, the next time the CPU gets to code. Start
        it with a reset, say, and then wait for result(path, size)."""
        path = os.path.join(self.work, "when-%x.bin" % code)
        if os.path.exists(path):
            os.remove(path)
        self.debug_when(code, ["savebin %s $%x %d" % (path, address, size)])
        return path

    def debug_when(self, code, commands):
        """Gives the debugger commands the next time the CPU gets to code. What
        they print goes to hatari.log."""
        self.breakpoints += 1
        path = os.path.join(self.work, "when%d.ini" % self.breakpoints)
        with open(path, "w") as handle:
            handle.write("\n".join(commands) + "\n")
        # A cartridge's address has flags in its top byte, and a 68030 keeps them.
        self.send("hatari-debug breakpoint pc & $ffffff = $%x :once :trace :file %s"
                  % (code & 0xFFFFFF, path))

    def long(self, address):
        return int.from_bytes(self.peek(address, 4), "big")

    def screenshot(self, name):
        """A PNG of the screen. In fast forward Hatari skips frames, so it can
        always show the same one of two that alternate. To see every frame, send
        "hatari-option --fast-forward off" and "hatari-option --frameskips 0"."""
        path = os.path.join(self.work, name + ".png")
        if os.path.exists(path):
            os.remove(path)
        self.send("hatari-debug screenshot " + path)
        return self.result(path, 100)

    def type(self, text):
        for char in text:
            shifted = char.isupper() or char == "_"
            code = SCANCODES["-" if char == "_" else char.lower()]
            if shifted:
                self.send("hatari-event keydown 0x%02x" % SHIFT)
            self.send("hatari-event keypress 0x%02x" % code)
            time.sleep(0.1)
            if shifted:
                self.send("hatari-event keyup 0x%02x" % SHIFT)

    def alive(self, counter=(FRCLOCK, 4)):
        """Whether the counter at (address, bytes) goes on. TOS's own counts
        frames: a halted CPU, or one lost with its interrupts off, does not.
        Code that takes the VBL vector over needs a counter of its own."""
        before = self.peek(*counter)
        for _ in range(20):
            time.sleep(0.25)
            if self.peek(*counter) != before:
                return True
        return False


# --------------------------------------------------------------- the tests

class Report:
    def __init__(self):
        self.failed, self.look = 0, []

    def add(self, passed, what, detail=""):
        self.failed += not passed
        print("  %s %s%s" % ("PASS" if passed else "FAIL", what,
                             ": " + detail if detail else ""), flush=True)
        return passed


def run(tests, machines, names, boot):
    need_emumd()
    if not os.path.exists(PLUGIN):
        sys.exit("no plugin at %s: run `emu_tests.py build` first" % PLUGIN)
    for machine in machines:
        if not os.path.exists(os.path.join(TOS_DIR, MACHINES[machine][0])):
            sys.exit("no %s in TOS_DIR (%s)" % (MACHINES[machine][0], TOS_DIR or "not set"))
    report = Report()
    for machine in machines:
        for name in names:
            print("%s, %s" % (machine, name), flush=True)
            emulator = Emulator(machine, os.path.join(
                LOGS, os.path.splitext(os.path.basename(PLUGIN))[0], "%s-%s" % (machine, name)))
            try:
                tests[name](emulator, report, machine, boot)
            except Stopped as problem:
                report.add(False, "the run ends", str(problem))
            finally:
                emulator.close()
    print("\n%s" % ("%d checks FAILED" % report.failed if report.failed
                    else "every check passed"))
    for path in report.look:
        print("LOOK %s" % os.path.relpath(path, REPO))
    return 1 if report.failed else 0


def main(description, port, ini_text, tests, default_machines):
    """The command line, with the app's own parts: what to widen in its sources
    (file, old, new, times), its mdfw.ini, and its tests by name. A test is
    called with (emulator, report, machine, boot), on a machine just started."""
    parser = argparse.ArgumentParser(description=description)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    commands.add_parser("selftest")
    commands.add_parser("build").add_argument("--jobs", type=int, default=2)
    runner = commands.add_parser("run")
    runner.add_argument("--machine", action="append", choices=MACHINES)
    runner.add_argument("--test", action="append", choices=tests)
    runner.add_argument("--boot", type=int, default=180,
                        help="seconds to wait for the menu (default: %(default)s)")
    args = parser.parse_args()
    if args.command == "check":
        return check(port, ini_text)
    if args.command == "selftest":
        return selftest()
    if args.command == "build":
        return build(port, ini_text, args.jobs)
    return run(tests, args.machine or default_machines, args.test or list(tests), args.boot)
