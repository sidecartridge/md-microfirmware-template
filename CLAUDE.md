# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

See also: `programming.md` (full shared-region table and budget rules), `README.md` (high-level region/userfw overview), `AGENTS.md` (host setup, copy-pasteable commands, and a symptom → fix table).

## What this repo is

Template for a **Sidecartridge Multi-device microfirmware app** targeting Atari ST / STE / MegaST(E). Each "app" is a UF2 image that runs on a Raspberry Pi Pico (RP2040) plugged into the Multi-device cartridge slot, emulating a ROM cartridge for the Atari while also handling networking, SD card I/O, and config. Public build/usage docs are at <https://docs.sidecartridge.com/sidecartridge-multidevice/programming/>.

## Build

Top-level build is driven by `build.sh` in the repo root:

```bash
# <board_type> = pico | pico_w | sidecartos_16mb
# <build_type> = release | debug, any case; anything else stops the build (both CMake Release — see below)
# <app_uuid_key> = UUID4 identifying this app, must match desc/app.json
./build.sh pico_w release 123e4567-e89b-12d3-a456-426614174000
# The same, with HTTPS downloads built in (the default builds HTTP only):
APP_DOWNLOAD_HTTPS=1 ./build.sh pico_w release 123e4567-e89b-12d3-a456-426614174000
```

Required host environment:
- ARM GNU Toolchain 14.2 — export `PICO_TOOLCHAIN_PATH` to its `arm-none-eabi/bin` dir.
- `atarist-toolkit-docker` (`stcmd`) — needed for the m68k target. It runs `docker run -it`, so it needs a TTY unless `STCMD_NO_TTY=1` is exported (the build scripts set it; see the gotcha below).
- SDK paths (auto-set from the repo if unset): `PICO_SDK_PATH`, `PICO_EXTRAS_PATH`, `FATFS_SDK_PATH`.

Build flow (orchestrated by `build.sh`). Every script stops at the first failing step (`set -Eeo pipefail`) with `ERROR: <script>: failed at line N`, and `build.sh` empties `dist/` before anything else, so a failed build leaves no UF2 or JSON behind:
1. Copies `version.txt` into `rp/` and `target/atarist/`.
2. Builds the Atari ST target (`target/atarist/build.sh`) via `stcmd make`. `main.s` has the first 2 KB and stops the assembly if it goes past them. Enforces an **8 KB hard limit** on `BOOT.BIN` (the cartridge code budget — `CHANDLER_CARTRIDGE_CODE_SIZE` in `rp/src/include/chandler.h`, mirrored as `CARTRIDGE_CODE_SIZE` in `target/atarist/src/main.s`); a build that exceeds it aborts with `ERROR: cartridge code is N bytes; limit is 8192`. A separate copy (`FIRMWARE.IMG`) is then padded to 64 KB to fill the entire shared region, and `firmware.py` converts it into `rp/src/include/target_firmware.h` (a C byte array embedded in the RP firmware).
3. Builds the RP firmware (`rp/build.sh`): pins submodule versions (pico-sdk 2.2.0, pico-extras sdk-2.2.0, fatfs-sdk v3.6.2), runs CMake, produces `rp/dist/rp-<board>.uf2`. The FatFs configuration lives at `rp/src/ff/ffconf.h` and shadows the submodule's default via `target_include_directories(... BEFORE PRIVATE)` in `rp/src/CMakeLists.txt`, so the `fatfs-sdk` submodule stays pristine.
4. Computes MD5, renames to `dist/<APP_UUID>-<VERSION>.uf2`, and substitutes UUID/MD5/version into `dist/<APP_UUID>.json` from the `desc/app.json` template.

### Build gotchas
- **Both build types are CMake `Release` (-O3).** `<build_type>` sets only `DEBUG_MODE` for both targets (`DPRINTF`, UART stdio and the SWD hooks on the RP, `_DEBUG` in the m68k assembly) and the dist filename, so a debug build runs the same optimised code as a release build and every harness tests what ships. Up to v1.2.x every build was `MinSizeRel`, because a `Release` build once broke at runtime with no reproducer recorded; Release with `DEBUG_MODE=1` did not even assemble until `tprotocol.h`'s inline `strh` took low registers only (`"l"`: Thumb-1's `strh` cannot use `ip`). `RP_CMAKE_BUILD_TYPE` overrides the CMake type in `rp/build.sh` and `tools/dev/flash.sh`, with a warning: `MinSizeRel` to compare against the old builds, `Debug` (-Og, and asserts and lwIP's debug checks on, since it lacks `-DNDEBUG`) to step through the code in a debugger. Such a build's ID carries its type (`+minsizerel`, `+cmakedebug`). Release costs about 48 KB more flash than MinSizeRel and 24 bytes of heap. An HTTPS build compiles mbedTLS itself `-Os` whatever the type: at -O3 every TLS handshake failed, bisected on the device to `library/gcm.c`.
- **`APP_DOWNLOAD_HTTPS` picks the download profile** (`rp/src/CMakeLists.txt`). Unset or `0`, the default: HTTP only, no mbedTLS linked, and lwIP keeps its HTTP sizes; an `https://` URL fails with `DOWNLOAD_HTTPSNOTBUILT_ERROR` instead of being fetched over plain HTTP. `1`: HTTP and HTTPS, chosen per URL, with mbedTLS, lwIP's ALTCP-over-TLS layer and the larger lwIP window and pbuf pool a 16 KB TLS record needs. The C code, `lwipopts.h`, the URL buffers in `download.h` and the build ID (`+https`) all follow it; `httpc.c` is compiled into the firmware target (not a library of its own) so it cannot see another value, and a source built without it stops with an `#error`. `tools/dev/flash.sh` reads it too and builds into `tools/dev/builds/<type>-https`. VS Code builds HTTP only unless its environment sets it.
- `RELEASE_DATE="YYYY-MM-DD HH:MM:SS"` fixes the date the images carry (the RP's debug banner, and the cartridge header's GEMDOS date and time), so two builds of one commit are byte-identical. Unset, it is the time of the build.
- `.vscode/cmake-variants.yaml` gives VS Code's CMake Tools the same two builds (CMake Release, `DEBUG_MODE`, the development UUID `44444444-4444-4444-8444-444444444444`). With no `RELEASE_VERSION` in the environment, CMake reads `rp/version.txt`.
- A stale `.git/modules/<submodule>/index.lock` stops the build at the pin step. Earlier scripts stepped over it and skipped the pin; if no git process is running, delete the lock.
- `CHARACTER_GAP_MS` must remain defined (700) in `rp/src/include/blink.h` — removing it breaks the RP build.
- `rp/build.sh` runs `git submodule update --init --recursive` and hard-`checkout`s the pinned revisions on **every** build, and `build.sh` deletes and recreates `dist/` first — any local edit inside a submodule, or anything left in `dist/`, is gone on the next build.
- Harmless VASM warnings during the m68k build (`target data type overflow`, `trailing garbage after option -D`) can be ignored.
- VASM/`stcmd` errors like `the input device is not a TTY` mean `stcmd` was invoked without a PTY. `target/atarist/build.sh` already exports `STCMD_NO_TTY=1` for every `stcmd` call it makes; you only need to export it yourself if invoking `stcmd` directly from a non-TTY context (CI, sub-shells, build wrappers). Without it `stcmd` fails. The build scripts stop on that; a `stcmd make` run by hand that fails leaves the previous `BOOT.BIN` in place, and an RP build from it displays garbage on the ST because `target_firmware.h` is stale.

### CI / release
- `.github/workflows/build.yml` builds `pico_w` on every pull request: release and debug, each with `APP_DOWNLOAD_HTTPS` 0 and 1, so the profile the default build leaves out cannot stop compiling unnoticed.
- `.github/workflows/release.yml` triggers on `v*` tags: builds, attaches UF2 + JSON to the GitHub Release, uploads to `s3://atarist.sidecartridge.com/`.
- `make tag` tags HEAD with the contents of `version.txt` and pushes the tag (which triggers release). It first runs `make check-release`, which stops unless `ACONFIG_VERSION_NUMBER` in `rp/src/include/aconfig.h` equals `RELEASE_ACONFIG_VERSION` in the `Makefile` (1). It reads the header from the last commit, and `release.yml` runs it too. Stored settings of another version are ignored and the defaults load: an app raises both together when a release must start its settings again, and a value used only while developing never reaches a tag. **In this template repo, don't tag** — a change lands as a `version.txt` bump plus a `CHANGELOG.md` entry; tagging/releasing is the repo owner's call. Apps generated from the template do tag.
- The app's release UUID is the `APP_UUID` secret of the GitHub repository. CI builds with it, on pull requests (`build.yml`) and on the tag `make tag` pushes (`release.yml`), and falls back to the development UUID `44444444-4444-4444-8444-444444444444` where the secret is not available (a fork's pull request, or a repository without it). Local builds (`tools/dev/flash.sh`, `build.sh` by hand) use the development UUID. Nothing needs building or testing locally with the release UUID.
- `upload_s3.sh <file>` is a manual one-off uploader; needs `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`.

### Tests / verification
Verification is: the build succeeds (including the 8 KB cartridge assertion), `tools/dev/emu_tests.py` passes in an emulated Atari, the UF2 boots on the device, and you interact with it manually over the serial debug console and the ST terminal menu.

- **EmuMD runs the firmware without hardware.** `emu_tests.py build`, then `run`, test the setup menu, the settings and both ways out of the menu on an ST (512 KB and mono too), an STE, a Mega STE, a TT and a Falcon, in several screen modes (`tools/dev/README.md` has the setup). Run it after a change to either side. `tools/dev/emu.py` is shared with other apps: put this app's tests in `emu_tests.py`. EmuMD has no PIO, DMA, XIP stream or RP2040 memory map and times nothing, so the bus, the capture ring and sign-off stay on the device. It is the submodule `emu/emumd`, set to `update = none` so that the firmware's build does not fetch it.

- `DPRINTF` / `DPRINTFRAW` (`rp/src/include/debug.h`) compile to nothing unless `_DEBUG != 0`, and `pico_enable_stdio_uart` is only turned on for debug builds — so a `release` UF2 prints nothing at all. Build with `./build.sh <board> debug <uuid>` to get a serial console. (Up to v1.2.1 `rp/src/CMakeLists.txt` turned `DEBUG_MODE=0` into `_DEBUG=1`, so every "release" build was a debug build; if a release build ever prints, check `-D_DEBUG=` in its `flags.make`.)
- On-chip debugging is via a Picoprobe/Debug Probe and the `cortex-debug` VS Code launch config in `.vscode/launch.json`; it needs `ARM_GDB_PATH` and `PICO_OPENOCD_PATH` exported. CMake source dir is `rp/src`, build dir is `rp/build`.
- The m68k side has no debugger: its only observable output is what it prints on the ST screen.

With a Raspberry Pi Debug Probe attached, `tools/dev/` turns that manual loop into something
repeatable (its `README.md` has the full command list):

- `console.py watch` captures the debug UART (921,600 baud) to `tools/dev/logs/console.log` with
  timestamps, and `since-boot` / `grep` / `wait` query the log while it runs. Only one program can
  hold the port, so use this instead of a serial terminal; other tools read the log, not the port.
  `wait` only matches lines that arrive after it starts.
- `flash.sh <debug|release>` builds out of tree in `tools/dev/builds/` incrementally (seconds, not
  a full rebuild), flashes over USB or the probe, then verifies over SWD that the RP booted the
  ELF, that its flash matches byte for byte, and that it carries the expected build ID.
- `swd.py` reads a *running* RP over SWD: `screen` renders the framebuffer as the ST sees it
  (a PNG), `text` prints the terminal buffer, `shared` dumps the sentinel/token/shared variables,
  `counters` reads the command channel's counters (commands answered, dropped, repeated, checksum
  errors, ring overruns, busy/gap/quiet time) without halting, `ring` decodes the commands the ST
  sent from the capture ring (`--mark` / `--since-mark` around a test), on release builds too,
  `heap` reads newlib's allocator, `crash` explains the last reboot and `postmortem` halts for
  backtraces. On debug builds `key`, `inject` and `app` drive the firmware through the devhooks
  mailbox (`rp/src/include/devhooks.h`): `swd.py key h` then `swd.py key $'\n'` runs the `h`
  menu command, `swd.py app heap_hold 16` holds 16 KB of heap. They rely on the ELF keeping its
  symbols and on the build ID in flash; both are part of every build.
- Neither this firmware nor the siblings expose picotool's USB reset interface, so `flash.sh`
  flashes through the probe (about 25 s with verification).
- Flash through the probe only with `swd.py program` (or `flash.sh --probe`, which uses it), never
  with OpenOCD's own `program`: halting the cores does not stop the RP2040's DMA, and while the ST
  touches the cartridge the ROM3 capture ring writes bus samples into the RAM the flash write is
  staged in. `swd.py program` stops every PIO state machine and DMA channel first.
- Three harnesses turn those tools into PASS/FAIL checks, each with a JSON report in
  `tools/dev/logs/`. `tools_harness.py` checks every tool against a debug build.
  `st_harness.py` runs `sttest.s` in place of `userfw.s` and tests the command path from the ST's
  side: the handover, the senders' flags and kept registers, bursts of small and 1 KB commands, an
  oversize frame, a long burst, and on a Mega STE the speed and cache at the handover (`--mste`
  sets them for the run). `power_cycles.py` counts cold boots that reach the setup menu.
  Power-cycle the ST sparingly; reset it through the sentinel for everything else (the harnesses
  do).

### Planning backlog (`docs/`)
`docs/epics/` holds the local planning notes (`cockpit.sh` regenerates `STATUS.md`; `ITERATIONS.md`
carries the narrative; `DECISIONS.md` the decisions and standing constraints). **The whole `docs/`
tree is gitignored** and lives only on the developer's machine.

- **Never name an epic, story, iteration or task in anything that is committed** — code comments,
  documentation, `CHANGELOG.md`, commit messages, PR descriptions. An identifier like
  `EPIC-03 STORY-01` tells a reader of this repository nothing and cannot be looked up, and a
  commit message cannot be scrubbed afterwards. Write what the code does and why instead: *"the
  heap limit now stops at the start of the cartridge mirror"*, not a pointer to a planning note.
- **Never reference a path under `docs/`** from anything that ships, for the same reason: someone
  who clones the repo has no `docs/`. Inline the information itself.
- Traceability runs the other way: once work lands, record the commit hash in the planning note.
- Before tagging a release, check:
  `git grep -IiE "EPIC-|STORY-|\bepics?\b|\bstor(y|ies)\b|docs/" -- . ':!CLAUDE.md' ':!.gitignore'`
  must come back empty (this section and the `.gitignore` entry are the only places the backlog
  is mentioned).

## Architecture

The firmware is a **two-target build**: m68k assembly that runs on the Atari ST is compiled into a ROM image, embedded as a C array inside the RP2040 firmware, and served back to the Atari over the cartridge bus that the RP2040 emulates via PIO + DMA.

### Atari ST side (`target/atarist/`)
- `src/main.s` — m68k cartridge boot + dispatch + terminal. Lives at `$FA0000` in the ST address space (ROM4 cartridge region). Defines the cartridge header (`CA_MAGIC`, `CA_INIT`, …), command magic numbers, and the shared-variable layout used to talk to the RP2040.
- `src/userfw.s` — **the primary extension point for app-specific m68k code.** `src/userfw.ld` places `main.s` at offset `0x0000` (2 KB budget) and `userfw.s` at offset `0x0800` (6 KB budget); `main.s` exposes the latter as `USERFW equ (ROM4_ADDR + $800)`. When the RP-side terminal command `f` ([F]irmware) is selected, the RP writes `CMD_START = 4` to the cartridge sentinel; the m68k's vsync-polled `check_commands` dispatches to `rom_function`, and `leave_to_userfw` puts the machine back as TOS had it and `jmp`s to `USERFW`. The default `userfw.s` is a Cconws demo that returns to TOS — replace its body with your own logic. The sentinel keeps `CMD_START`, so every later ST boot runs the user firmware again, as an app's emulation mode would; a short SELECT press restarts the RP into the setup menu (and clears the window), and the next ST reset shows the menu. It includes `inc/sidecart_layout.s` (the window and the command channel, shared with `main.s`), the macros and, at its end, the senders followed by the NOP tail. Its code must be PC-relative: it is linked at offset `$0800`, not at `$FA0800`.
- Adding more m68k modules: add a new `.text_<name>` section in `userfw.ld`, mirror the offset with an `equ (ROM4_ADDR + $????)` in `inc/sidecart_layout.s`, and add the `.o` target to `target/atarist/Makefile` (same pattern as `gemdrive.ld` in `md-drives-emulator`).
- Built via `stcmd make release` (m68k assembler in Docker); the cartridge image (header + all `.text_*` sections) must fit in 8 KB. A 64 KB padded copy is then converted to `target_firmware.h` for inclusion in the RP build.

### Shared 64 KB cartridge region
The Atari ST sees a 64 KB window at `$FA0000`–`$FAFFFF` (mirrored RP-side at `0x20030000`). This is the **single source of truth** for any cross-target data layout — both sides derive every offset symbolically from constants in `rp/src/include/chandler.h` (RP-side) and `target/atarist/src/main.s` (m68k side). **Apps must never hard-code an address inside this region** — always reference the named offset/symbol.

| Offset | Symbol | Size | Purpose |
| --- | --- | --- | --- |
| `$FA0000` | cartridge image | 8 KB | m68k header + all `.text_*` sections (hard limit) |
| `$FA2000` | `CMD_MAGIC_SENTINEL` | 4 B | m68k polls here for NOP/RESET/command words |
| `$FA2004` | `RANDOM_TOKEN`, `RANDOM_TOKEN_SEED`, reserved, then 60 × 4 B indexed shared variables | 256 B | fixed-offset metadata block, ends at `$FA2100` |
| `$FA2100` | high-res translation table | 512 B | start of `APP_BUFFERS` |
| `$FA2300` | `APP_FREE` | ~48 KB | contiguous arena for app buffers |
| `$FAE0C0` | `FRAMEBUFFER` | 8000 B | 320×200 monochrome framebuffer; sits at the top of the region so an overrun walks off the end of the 64 KB window instead of corrupting the metadata block |

See `programming.md` for the full table and budget rules.

### RP2040 side (`rp/src/`)
- `main.c` — goes straight to Booster when SELECT is held at power-on (`select_heldAtStart()`, before anything else: the way out of an app that hangs), sets clock/voltage, calls `gconfig_init` (global config) then `aconfig_init` (per-app config), and hands off to `emul_start()`. If config init fails it jumps to the **Booster** app via `reset_jump_to_booster()` to bootstrap. **Don't add features to `main.c`** — put them in `emul.c` or a new module.
- `emul.c` / `emul.h` — the application's main loop and entry point. This is where to add new features. `emul_start()` runs the fixed bring-up order: copy `target_firmware` into `ROM_IN_RAM` → `init_romemul(false)` → `commemul_init()` → `chandler_init()` + `chandler_addCB(...)` → display → SD → network → `init()` → main loop. The RP-side terminal UI is a `commands[]` table (`{"f", cmdFirmware}`, …) handed to `term_setCommands()`; add a menu command by adding a row plus its handler.
- `romemul.c` / `romemul.pio` — ROM4 **read** engine: a PIO SM latches the 16-bit address, and a chained DMA pair reads that offset out of `ROM_IN_RAM` and pushes it to the PIO TX FIFO. Fully DMA-driven, no IRQ, no CPU. Driven by the `READ_*` / `WRITE_*` GPIOs in `include/constants.h`. Changing these files produces very strange bugs.
- `commemul.c` / `commemul.pio` — ROM3 **command** capture: a PIO SM on `ROM3_GPIO` plus one ring-mode DMA channel continuously records every ROM3 access into an 8,192-sample (16 KB) ring, sized in `commemul.c` from the largest frame the ST can send with its retries. Drained by polling (`commemul_poll`), never by IRQ. A reader that falls a whole ring behind is counted in `commOverruns` and the unread samples dropped; the DMA is re-armed long before its transfer count runs out.
- `chandler.c` / `include/chandler.h` — the polled command dispatcher on top of `commemul` + `tprotocol`, and the RP-side source of truth for the shared-region offsets (`CHANDLER_*`).
- `gconfig.c` / `aconfig.c` — global vs per-app configuration stored in dedicated flash sectors, on top of `settings/` (a key-value store).
- `network.c`, `httpc/`, `download.c` — Wi-Fi (CYW43, lwIP poll mode), lwIP's HTTP client, and downloads to the SD card: over http:// in every build, over https:// with `APP_DOWNLOAD_HTTPS=1` (encrypted, but the server's certificate is not verified: there is no CA bundle and no wall clock). `download_poll()` never waits, follows up to 5 redirects and retries a failed hop twice; only a 2xx response reaches the file, and any failure deletes the temporary file and says why (`download_getError()`, `download_getHttpStatus()`). Nothing in the template calls it: debug builds drive it over SWD with `tools/dev/download_harness.py` (`devdownload.c`).
- `sdcard.c`, `hw_config.c` — FatFs over SPI/SDIO via the bundled `fatfs-sdk`.
- `display.c`, `display_term.c`, `term.c`, `u8g2/` — terminal-style display rendered into the Atari framebuffer at `$FAE0C0` and/or a local OLED.
- `blink.c`, `select.c`, `reset.c`, `tprotocol.c` — LED Morse status, the SELECT button, soft reset/jump-to-booster, command-protocol parser and `TPROTO_*` payload accessors.

### Command path (Atari ST → RP2040)
The cartridge port is read-only, so the m68k sends commands by *reading* from addresses inside ROM3 (`$FB0000`+); the low 16 bits of each address are the data. `tprotocol.c` reassembles that address stream into framed commands (`0xABCD` header, command id, payload size, payload, checksum).

The whole path is **polled, not interrupt-driven** (since template v1.1.0):

```
m68k reads $FB….  →  commemul PIO+DMA ring  →  chandler_loop()  →  tprotocol_parse
                                                      ↓ (complete + checksummed)
                                        registered callbacks, in registration order
                                                      ↓
                        chandler writes the random-token reply into shared memory
```

- Register handlers with `chandler_addCB(cb)` after `chandler_init()`; signature is `void cb(TransmissionProtocol *p, uint16_t *payloadPtr)`, with `payloadPtr` already advanced past the 32-bit random token. Read parameters via the `TPROTO_GET_*` macros and write results back with `memfunc.h` helpers — never with raw pointer arithmetic, because of the endianness swap.
- **`chandler_loop()` must be called from every loop that can block.** The main loop calls it, and so must any long-running wait: `emul.c` installs `emul_pollTick` (`chandler_loop(); term_loop(); select_poll();`) via `network_setPollingCallback()` for the multi-second Wi-Fi connect. Passing `term_loop` alone drops commands.
- **SELECT is watched on core 0 by `select_poll()`, which never blocks.** Call it wherever `chandler_loop()` is called (the main loop and `emul_pollTick` do). A GPIO edge interrupt records a press made while no loop could poll, and the poll handles it later. A short press restarts the RP. A press held for `SELECT_LONG_RESET` (10 s) is a factory reset: `reset_deviceAndEraseFlash()` erases the global settings, and Booster then clears every app's settings. `select_configure()` runs right after the display comes up, before the SD card and the network; never call it in `main()` too, as the SDK panics on the second call. Nothing starts core 1. A SELECT watcher on core 1 ran the long press's flash erase while core 0 executed from the same flash, and both cores faulted until a power cycle. `tools/dev/select_harness.py` checks the presses over SWD.
- The m68k waiter requires the RP to advance `RANDOM_TOKEN_SEED` (a strictly-incrementing counter), not just echo `RANDOM_TOKEN` — echoing alone is indistinguishable from open-bus reads when no cartridge is present. Preserve that invariant in `chandler.c`.

#### What each side may assume about the other
The ST side is `target/atarist/src/inc/sidecart_functions.s` (`send_sync_command_to_sidecart` and its write variant, wrapped by the `send_sync` / `send_write_sync` macros); the RP side is `chandler.c` + `tprotocol.h`. Rules that hold across both, each learned on hardware:

- **The ST's timeout is a spin count, not time, and it is per file.** `COMMAND_TIMEOUT` (`$FFFF`) counts iterations of the token-compare loop, so it shrinks as the CPU gets faster, and each module that includes `inc/sidecart_functions.s` has its own copy.
- **On a Mega STE the cache must be off while the ST talks to the cartridge; the speed does not matter.** Measured on a Mega STE (TOS 2.06) in md-drives-emulator: at 16 MHz without the cache commands work as at 8 MHz; with the cache on they never reach the RP. `main.s` clears bit 0 of `$FFFF8E21` from `pre_auto` (by the `_MCH` cookie) until it hands over, and puts the user's setting back on both ways out (`leave_to_gem`, `leave_to_userfw`); user firmware wraps each send in `megaste_cache_off` / `megaste_cache_back`. Never step the machine down to 8 MHz. Measured here too, with `st_harness.py --mste`: every check passes at 8 MHz, 16 MHz and 16 MHz with the cache. A reset, the ST's own `jmp` through `$4` included, leaves the machine at 8 MHz with no cache, and stock TOS 2.06 keeps that, so the setup menu and a user firmware started from it run at 8 MHz; the user's setting arrives later, from XControl.
- **The ST says hello, then publishes the machine and TOS, at every boot.** `main.s` first sends `CMD_ST_HELLO` (`$FF01`, `CHANDLER_ST_HELLO`, no payload) until it is answered, then calls `detect_hw` and `get_tos_version`, which send `CMD_SET_SHARED_VAR` (`$FF00`, `CHANDLER_SET_SHARED_VAR`). chandler answers both itself, before any callback. The hello makes `chandler_stPresent()` true and `chandler_consumeStBoot()` true once, on which `emul.c` drops what was typed before the reset and redraws the menu; the random token and seed carry on across ST boots on purpose. `$FF00` makes `chandler_consumeSharedVarSet()` true once (the menu redraws its Atari line on it, rather than reading the variables on a timer) and sets shared variable 0 (the `_MCH` cookie, 0 for an ST) and 1 (ROM TOS version << 16 | GEMDOS `Sversion`). The senders' Mega STE and 68030 checks read variable 0.
- **What a send keeps**, measured on an ST. `send_sync` keeps d1-d6 and destroys d0, d7, a0-a1; `send_write_sync` keeps d1-d5 and a4 and destroys d0, d6 (its retry count), d7, a0-a1 (both also a2-a3 when `COMMAND_SYNC_USE_DSKBUF` is not 0). Both return with `d0 = 0` and Z set on success, so callers may branch on the flags. The senders leave a0-a1 pointing into the ROM3 command window: a payload read through them is itself sampled by the RP and fails the checksum on every retry. Take what you need into a kept register before the send.
- **Read the cookie jar only on TOS 1.06 or newer** (the word at 2 after the address in `$4F2`). Older ones have no jar and keep `$5A0` through a reset, so it can be an earlier program's pointer: in EmuMD with TOS 1.04, following it halted the CPU, with an odd address or with a jar that said Mega STE. `detect_hw` and `megaste_take` check; user firmware carries its own copy of `detect_hw`, so an app must rebuild it to get the check.
- **The setup menu draws in ST low, ST high and the TT's 1280x960 mono.** Any other mode (ST medium, a TT's or a Falcon's own) is switched to ST low while the menu is shown. This part of `main.s` is the same code as the Booster's terminal: change both together. It keeps what it must put back in a4, a5 and d7's high word, and the screen in a6, from `start_rom_code` to `leave_terminal`; `send_sync` keeps them, `send_write_sync` does not, so save a4 and d7 around it. Every way out of the menu jumps from the copy in RAM to the cartridge (`leave_to_gem`, `leave_to_userfw`), because a change of resolution can write over the copy, and calls `leave_terminal` once.
- **A 68030 (TT, Falcon) runs code copied into RAM from a stale instruction cache** unless it is cleared after the copy (CACR's CI bit). This applies to the senders' wait loop when `COMMAND_SYNC_USE_DSKBUF` is not 0, and to anything else copied into RAM and run.
- **Each send runs inside `cartridge_guard`, in supervisor mode only.** On a 68030, by the `_CPU` cookie and not `_MCH` (a Falcon can have a 68060, where its PMOVE crashes), it makes data reads below 16 MB uncached through TT0 and puts TT0 back. Without TOS 4.04's own "cache inhibit" mark a real Falcon loses bit 0 of every address. Proven on a real Falcon with the mark cleared and the data cache off, with `st_harness.py --no-mark`: every command arrives, and none with `--no-guard`. Not proven with the data cache on, where md-devops' test hung and whether the sender or TOS hung is not known. The emulator does not lose the bit. From user mode a send is a bus error on every machine, unless the module sets `SENDER_GUARD equ 0`. The guard changes d7 and the flags, so it ends with `tst.w d0`: keep that, callers branch on Z. `main.s` calls `clear_caches` before each look at the sentinel.
- **End every m68k module with a NOP tail** after `include "inc/sidecart_functions.s"` (`even`, eight `nop`s, a `<module>_end:` label). `firmware.py` strips trailing zeros, the RP copies only `target_firmware_length` words, and the write sender and the 68000's prefetch read past the end of the loop: without the tail those bytes are uninitialised RP RAM.
- **A retry is a new command.** The macros resend up to `CMD_RETRIES_COUNT` times, each with a *fresh* token (the token is the seed read just before sending). The RP may already have executed the first attempt, so a command must be idempotent or carry its own sequence number.
- **Token + seed is a two-phase commit.** The RP stores the token and then the seed; the ST accepts an answer only when the token matches *and* the seed has moved. That also covers absent hardware and a freshly zeroed window.
- **The sentinel is a level, not a queue.** The ST samples `CMD_MAGIC_SENTINEL` once per vsync, only while it is in its poll loop — not inside `send_sync`, not after `jmp USERFW`. A value written once and then replaced can be missed.
- **The two sides reboot independently.** The RP rewrites the 64 KB window when it boots, so anything the ST published at its own cold boot is gone after an RP-only reboot. Until the ST's next hello the setup menu says so and `[F]irmware` is refused, since user firmware relies on what the ST publishes at boot. The ST's print loop survives that (it runs from RAM and is stateless); `leave_to_userfw` does `jmp USERFW` into cartridge ROM, so user firmware that must outlive an RP reboot or a reflash has to relocate itself to RAM first.
- **Answer first.** In `chandler_loop()` the token write is what releases the ST; an LED pulse (on a Pico W that is a CYW43 bus transaction), a blocking `DPRINTF`, or any other slow work goes after it.

The RP drains the ring on every pass of its main loop and never waits: measured on an ST, about 2 ms per command with a 4-byte payload and 3 ms with 1 KB. The parser drops a frame whose payload size is past its buffer, and its 50 ms silence window restarts on every sample. Bringing Wi-Fi up blocks and drains nothing: `network_wifiInit()` took about 0.9 s on a Pico W, and at power-on the ST's boot hello waited that out, which it can, since `main.s` resends it until it is answered. Wi-Fi is polled every 10 ms from the same loop, which is plenty for lwIP's timers. Polling on every pass also works. A HardFault inside `cyw43_arch_poll()` once blamed on that, and seen again right after flashing, was the tools: OpenOCD's `rp2040.cfg` put its work area at `0x20010000`, then this firmware's Wi-Fi async context, and `verify_image` left its CRC routine there (the context's first word read `0x20004602`, the routine's first two instructions, both times). `tools/dev/swd.py` now moves the work area to `SCRATCH_X`, and three new images polling on every pass ran clean.

Known defects in this path as the code stands — check before building on it:

- A debug build prints its banner, the flash layout and the settings dumps *before* `emul_start()` makes the cartridge live, so a power-cycled ST can boot into GEM on a debug build and into the menu on a release build. At 921,600 baud the cartridge is live 43-69 ms after the banner, and three power cycles of an ST (TOS 1.04) all reached the menu, with the ST's hello 1.1 s after the banner; a machine that probes the cartridge sooner than that is not measured.

### Memory layout (`rp/src/memmap_rp.ld`)
The RP2040's 2 MB flash is sliced into named regions, and code is responsible for not stomping on them:

| Region | Origin | Length | Purpose |
| --- | --- | --- | --- |
| `FLASH` | `0x10000000` | 1024 K | App code |
| `ROM_TEMP` | `0x10100000` | 128 K | Scratch area for loaded ROMs |
| `BOOSTER_APP_FLASH` | `0x10120000` | 768 K | Reserved for the Booster app (do not write from this app) |
| `CONFIG_FLASH` | `0x101E0000` | 120 K | 30 sectors of per-app config |
| `GLOBAL_LOOKUP_FLASH` | `0x101FE000` | 4 K | UUID → config-sector lookup |
| `GLOBAL_CONFIG_FLASH` | `0x101FF000` | 4 K | Global config |
| `RAM` | `0x20000000` | 192 K | Normal RAM (data, BSS, heap) |
| `ROM_IN_RAM` | `0x20030000` | 64 K | The cartridge window the ST reads at `$FA0000` |
| `SCRATCH_X` / `SCRATCH_Y` | `0x20040000` / `0x20041000` | 4 K each | Core 1 (never started) / core 0 stacks; core 0 has all 4 K of `SCRATCH_Y`, and with HTTPS downloads `SCRATCH_X` too |

The heap's limit, `__StackLimit`, is the end of `RAM`, where the cartridge window starts: the SDK's
`sbrk` stops there, and with `PICO_MALLOC_PANIC=0` (set before `pico_sdk_init()` in
`rp/src/CMakeLists.txt`, the only place it reaches the SDK's `malloc.c`) malloc returns NULL instead
of panicking. Every allocation in `rp/src` checks for NULL. Up to v1.2.1 the limit included the
window, and a large allocation was handed addresses inside the image the ST reads.
`PICO_HEAP_SIZE` (32 KB) is the heap the link guarantees: a build whose static data leaves less
fails with ``region `RAM' overflowed``. Measured after boot and the menu commands: 13.1 KB.

Core 0's stack is all of `SCRATCH_Y` (`PICO_STACK_SIZE` 4 KB) with an MPU guard on its bottom 32
bytes (`PICO_USE_STACK_GUARDS`): an overflow is a HardFault, which `fatfs-sdk`'s crash handler
records in `crash_info_ram` and resets. Measured by painting the stack over SWD, the setup menu,
its commands and an ST reboot reach 1,696 bytes, and the boot with the Wi-Fi connect 1,392. Up to
v1.2.1 the terminal copied a 4 KB protocol slot onto the stack, the same run reached 7,360 bytes,
through core 1's stack, and stopped 832 bytes short of the cartridge window. Keep large buffers off
the stack: `tools/dev/stackdepth.py` on a `tools/dev/measure_builds.sh` build lists every frame.

The download profile (`APP_DOWNLOAD_HTTPS`) changes the budget. Measured with
`tools/dev/download_harness.py`'s downloads, redirect chains and RSA-2048 and ECDSA handshakes
included:

- **HTTP (the default):** the numbers above. A release build of v1.4.0: flash 505,500 bytes,
  static RAM 60,784, heap 128,512. Downloads took core 0's
  stack to 1,892 bytes and lwIP's pools to 5 of 12 pbufs and 4 of 16 segments, with no failed
  allocation.
- **HTTPS:** the larger lwIP window and pools cost every build about 31 KB of static RAM (release:
  static RAM 92,488, heap 96,808). An app that downloads also gets mbedTLS, about 120 KB of
  flash (debug build: 571,984 → 694,328 bytes; the template itself calls no download, so its
  release image leaves it out), and TLS sessions on the heap, about 40 KB at the peak. A TLS
  handshake took core 0's stack to 3,376 bytes (Cloudflare's elliptic-curve one; 2,000-2,400 for
  RSA servers), too close to 4 KB, so an HTTPS build gives core 0 `SCRATCH_X` as well: 8 KB, the
  guard at its bottom (`__core0_stack_takes_scratch_x` in `memmap_rp.ld`). These peaks are
  v1.3.0's, before the SHA-384 cipher suites. The debug build's heap,
  61.0 KB, peaked at 49.0 KB (9.1 KB at rest). lwIP's pbuf pool peaked at 25 of 32, with no
  failed allocation; with 24, a 1 MB HTTPS download ran it out twice, because the TLS layer
  decrypts into pool pbufs and `download.c` holds the body until the card has taken it.

The build assumes Core 0 owns flash writes (`PICO_FLASH_ASSUME_CORE0_SAFE=1`). The PIO bus emulation runs hot — Core 0 also overclocks to 225 MHz at `VREG_VOLTAGE_1_10`.

### App identity
`CURRENT_APP_UUID_KEY` (set from the `APP_UUID_KEY` env var at CMake time, with a placeholder default) is the app's UUID4. It must match the `uuid` field in `desc/app.json` and is used as the key into `GLOBAL_LOOKUP_FLASH` to find this app's config sector. Mismatch → app jumps to Booster.

## Publishing

A successful build leaves three files in `dist/`: `<APP_UUID>-<VERSION>.uf2` (the firmware users install), `<APP_UUID>.json` (the app descriptor) and `rp.uf2.md5sum` (a byproduct; its hash is already inside the descriptor).

The descriptor is generated, not hand-written. Edit `desc/app.json`: fill in `name`, `description`, `image`, `tags`, `devices` and `binary`, and **leave `<APP_UUID>`, `<APP_VERSION>` and `<BINARY_MD5_HASH>` as placeholders** because `build.sh` substitutes them on every run. Write the `binary` URL with those placeholders too, so it tracks the version across releases. `build.sh` aborts if `desc/app.json` is missing.

Getting an app into the public catalogue that Booster downloads is **one pull request** against [`sidecartridge-microfirmwares-store`](https://github.com/sidecartridge/sidecartridge-microfirmwares-store), adding an origin that points at an `apps.json` you host yourself. The store keeps a pointer, not a copy, so later releases need no further pull request. Walkthrough: <https://md-store.sidecartridge.com/build/atari-st/11-get-listed.html>

For an assistant that does not read this file automatically, the same guide publishes a portable copy of the architecture and the hard constraints at <https://md-store.sidecartridge.com/build/atari-st/context.md>. It supplements this file; where the two disagree, this file wins.

## Editing guardrails

- **Never modify** `pico-sdk/`, `pico-extras/`, or `fatfs-sdk/` — they are git submodules pinned to specific upstream revisions, and the build re-pins them on every run. To change FatFs configuration, edit `rp/src/ff/ffconf.h` (project-owned override); the include path is set up so this file wins over the submodule's default.
- **Never remove the credit to Neil Rackett for EmuMD**, in `README.md` and at the head of `tools/dev/emu.py`. Every repository that uses EmuMD carries it, apps made from this template included.
- **An app only reads Booster's global settings (`gconfig_getContext()`) and never changes them.** The one exception is the factory reset, `reset_deviceAndEraseFlash()`. An app writes only its own settings, with `aconfig_getContext()`. `tools/check_global_settings.py` stops GitHub's builds on anything else.
- **Each app keeps its files in a folder of its own on the SD card, never another app's or a shared `/test`.** An app made from this template changes the default `FOLDER` in `aconfig.c` before its first build: CMake stops if the repository's `origin` has another name and the folder is still the template's or `/test`.
- **With the development UUID, `FOLDER` is always the app's own default**, whatever is stored (`forceDevFolder()` in `aconfig.c`): apps in development share one settings sector. With a final UUID the stored folder is used. Every app made from this template keeps this.
- Don't touch `main.c` for feature work — start in `emul.c`.
- Match the existing C style (clang-format config in `.clang-format`, clang-tidy in `.clang-tidy`). VS Code runs both. The command-line build runs neither, so a clean build is not a clang-tidy pass.

---

## Working style

These behavioral guidelines bias toward caution over speed. For trivial tasks, use judgment.

### 1. Think before coding

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them — don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

### 2. Simplicity first

Minimum code that solves the problem. Nothing speculative.
- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

### 3. Surgical changes

Touch only what you must. Clean up only your own mess.
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it — don't delete it.
- When your changes orphan an import/variable/function, remove it. Don't remove pre-existing dead code unless asked.

The test: every changed line should trace directly to the user's request.

### 4. Goal-driven execution

Define success criteria. Loop until verified.
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan with a verification check per step.

### 5. No AI attribution

Never add AI-tool attribution to commits, PR descriptions, code comments,
docs, or any other artifact. This means **no**:
- "Generated with Claude Code", "Co-authored by Claude", "Made with ChatGPT",
  or any similar phrasing.
- `Co-Authored-By: Claude …`, `Co-Authored-By: ChatGPT …`, or any other
  AI co-author trailer.
- "AI-assisted", "written with the help of an LLM", etc., as comments or
  changelog entries.

Write the message as the human author. Do not mention AI tools used to
produce the work.
