# Changelog

## v1.4.0 (unreleased)

### Before you update an app built from v1.3.x

- **Sending a command from user mode now crashes, on every machine**, a
  plain ST included: the senders read a system variable to know the
  processor, a bus error in user mode. Code that runs from `main.s` or
  `userfw.s` is in supervisor mode and needs nothing. A module that sends
  from user mode puts `SENDER_GUARD equ 0` before
  `include "inc/sidecart_functions.s"`, and does without the 68030
  protection below.
- **Every module that includes `inc/sidecart_functions.s` grows by about
  140 bytes.** `SENDER_GUARD equ 0` gives back 110 of them. New global
  names in that file, which an app's own code can no longer use:
  `cartridge_guard`, `guard_done`, `empty_data_cache`, `cpu_type`,
  `clear_caches`, `_sysbase` unless it is defined before the include, and
  `find_cookie` in `main.s`.
- **`main.s` has about 110 bytes left** of its 2 KB (it had about 440),
  and the assembly now stops when it goes past them. If you added code
  there, `DRAW_TT_HIGH equ 0` gives back about 120: the menu is then
  unreadable on a TT's large mono monitor.
- **Your own dispatch to the user firmware goes in `leave_to_userfw`**,
  after `bsr leave_terminal`, and no longer in `rom_function`; the same
  for the way to GEM, `leave_to_gem` and not `boot_gem`. Without
  `leave_terminal` the user firmware starts in the menu's resolution, with
  its `_conterm`, and a TT's speaker stays off.
- **The setup menu's loop in `main.s` keeps a4, a5, a6 and d7's high
  word** from its start until `leave_terminal`. Code you added there must
  keep them too.
- **SELECT held down while switching on must go straight to Booster**, in
  every app: it is the way out of one that hangs or cannot read its
  settings. The first lines of `main()` do it, with
  `select_heldAtStart()`. If you keep your own `main.c`, add them, before
  anything else. Don't call `select_configure()` there: `emul_start()`
  calls it later, and the SDK panics on the second call.
- **A terminal command no longer gets the keys typed while it runs**, so
  one that waits for a key through `term_loop()` waits for ever.
- **Your app needs a folder name of its own.** The build stops if the
  default `FOLDER` in `aconfig.c` is still `/test` or the template's. A
  folder already stored by an installed app does not change, but a new
  name does not move the files of the old one.
- **With the development UUID, `FOLDER` is always the app's own default.**
  If you keep your own `aconfig.c`, copy `forceDevFolder()` and its call
  (see Fixed).
- **The user firmware starts with `_conterm` as TOS had it**, and not with
  the menu's bit 3 set. If it reads the shift keys with `Bconin`, it must
  set that bit itself.
- **`make tag` needs `RELEASE_ACONFIG_VERSION` in the `Makefile`** to be
  your app's settings version, if that is not 1. Commit it: the release
  workflow checks it too.

### Changed

- **`make tag` checks the settings version first.** It runs the new
  `make check-release`, which stops with an error unless
  `ACONFIG_VERSION_NUMBER` in `rp/src/include/aconfig.h` equals
  `RELEASE_ACONFIG_VERSION` in the `Makefile` (1), so a value used only
  while developing never reaches a release. It reads the last commit, and
  the release workflow runs it too. An app that raises the
  version, to start its stored settings again from the defaults, raises
  both.
- `CLAUDE.md` says where the release UUID lives: the `APP_UUID` secret
  of the GitHub repository, used by CI on pull requests and on the tag,
  with the development UUID as the fallback and for local builds.
- **The setup menu shows on a TT and a Falcon**, in colour and mono, and
  on an ST in medium resolution. It switches to ST low where it must, and
  puts the resolution back before GEM or the user firmware starts. On a TT
  the internal speaker is off while the menu is shown. The code is shared
  with the Booster and based on Neil Rackett's work. Tested on a
  real Falcon and on an emulated TT.
- **Commands arrive from a Falcon that caches the cartridge.** TOS 4.04
  marks the cartridge "cache inhibit" for the 68030. With that mark
  cleared, bit 0 of every address is lost and no command arrives. Each
  send now makes the cartridge uncached for itself, on a 68030 only, and
  the setup menu empties the data cache before it looks for the RP's
  orders. The cure comes from md-devops. On a real Falcon with the mark
  cleared and the data cache off, every command arrives with it and none
  without it. It is not proven with the mark cleared and the data cache
  on: that test hung the Falcon in md-devops, and whether the sender or
  TOS hung is not known. A 68040 or a 68060 is not covered.
- **The firmware runs in an emulated Atari**, with EmuMD by Neil Rackett
  and its fork of Hatari. `tools/dev/emu_tests.py` builds it and tests the
  setup menu, the settings and both ways out of the menu on an ST, an STE,
  a Mega STE, a TT and a Falcon. EmuMD is the submodule `emu/emumd`, which
  the firmware's build does not fetch. `tools/dev/README.md` has the setup.
  An app that uses it keeps the credit in `README.md`.
- **SELECT held down while switching on goes straight to Booster**, before
  the clock, the settings or anything else. With the button up it takes
  about 50 microseconds, by the code. Tested on a Falcon.
- **GitHub's builds stop if the code could change Booster's global
  settings**, which an app only reads (`tools/check_global_settings.py`).
  The factory reset is the one exception.
- **`[X]` asks before it leaves for Booster**, in a window over the menu:
  `Y` leaves, `N` or `Esc` goes back to the menu, and no other key does
  anything. An app can ask its own questions the same way:
  `display_termQuestion()` draws the window and `term_setKeyHandler()`
  gives the keys to the app until they are answered. `cmdBooster` in
  `rp/src/emul.c` is the example.
- CI installs `stcmd` from the atarist-toolkit-docker v1.5.0 installer
  (it was v1.2.1). The image it runs does not change.
- **An HTTPS build accepts certificates signed with SHA-384**, as P-384
  CAs sign them; before, the handshake with such a server failed. It also
  offers the SHA-384 cipher suites now, AES-256 first. HTTP builds do not
  change. Not tested on a Pico W yet.
- `.clang-tidy` lets `module_camelBack` function names through, and two
  checks that do not suit this C code are off.

### Fixed

- **The template's folder on the SD card is `/md-microfirmware-template`**,
  and not `/test`, which the apps made from it copied and so shared. It is
  created by the first download, and no longer at every start.
- **An app in development no longer uses another app's folder on the SD
  card.** They all share the development UUID and so the stored settings,
  and one could fill the folder another had saved. With that UUID the
  stored `FOLDER` is now ignored and the app's default is used, so a
  `FOLDER` you save lasts until the next restart. With the app's own UUID
  nothing changes.
- **A key typed while a command runs is dropped** instead of running a
  second command inside the first. `term_setBusy()` does the same for
  long work outside a command.
- **`erase` leaves the default settings in RAM.** It used to leave none,
  and a download after it read its folder through NULL. A download
  without a `FOLDER` setting is refused.
- **Global settings**: the defaults table is passed with its own size (the
  load read past its end), and stored entries are read up to the area's
  slots, in any order, not just as many as there are defaults.
- **A stored settings key is read within its 30 bytes.** The erased flash
  after the last entry has no terminator, and the check read past it.
- **Leaving the setup menu puts `_conterm` back.** The menu sets its bit 3,
  the shift keys' state with every key, and GEM and the user firmware
  started with it still set.
- **An ST with TOS 1.04 or older no longer crashes at a reset over an old
  cookie jar.** Those versions have no jar and keep its pointer through a
  reset, so the cartridge could follow one an earlier program left, or take
  the ST for a Mega STE. `detect_hw` and `megaste_take` now look for the jar
  on TOS 1.06 or newer only. User firmware that includes
  `sidecart_functions.s` gets this when it is rebuilt.
- `MAX_PROTOCOL_PAYLOAD_SIZE` is in parentheses: the payload buffer was
  4,160 bytes instead of 2,112.
- The ROM3 capture ring has its own section at the start of RAM, so its
  16 KB alignment no longer leaves a gap before `.bss`.
- Commands injected by the probe get no answer and are counted apart
  (`chandlerInjected`, shown by `swd.py counters`).
- `main.s` copies its code to RAM in whole longs, rounded up, so its last
  word is never left behind.
- `reset_device()` prints its wait once.
- `tools/dev/stackdepth.py` gives one answer for one build. It could
  report less stack than the build needs: measure again any figure a
  decision rests on.

## v1.3.0 (2026-09-29) - release

A reliability release. The command path between the ST and the RP now
answers at once and survives bad input, the ST says who it is at every
boot, a release build is a release build, the memory has limits that
hold, downloads can use HTTPS, and the checks this release was verified
with ship in `tools/dev/`. Measured on an ST (TOS 1.04) and a Mega STE
(TOS 2.06).

### Before you update an app built from v1.2.x

- **Release builds print nothing.** Up to v1.2.1 `DEBUG_MODE=0` still
  compiled `_DEBUG=1`, so every release UF2 was a debug build. Build
  with `debug` to get the serial console.
- **The debug console runs at 921,600 baud** (it was 115,200). Set your
  serial terminal to match.
- **Both build types are CMake `Release` (-O3)** (they were
  `MinSizeRel`); `debug` only adds `DEBUG_MODE=1`. `RP_CMAKE_BUILD_TYPE`
  builds another CMake type, with a warning. The build type must be
  `release` or `debug`, in any case; anything else stops the build.
- **`CMD_SET_SHARED_VAR` is `$FF00`** (it was 1, the terminal's
  keystroke command). The RP answers it, and the new `CMD_ST_HELLO`
  (`$FF01`), itself, before any callback.
- **SELECT's blocking helpers are gone**: `select_coreWaitPush()`,
  `select_coreWaitPushDisable()`, `select_waitPush()` and
  `select_checkPushReset()`; the first ran a watcher on core 1. Call
  `select_poll()` wherever you call `chandler_loop()`, and register the
  actions with `select_setResetCallback()` /
  `select_setLongResetCallback()`.
- **Core 0's stack is 4 KB**, all of `SCRATCH_Y` (it was 2 KB), with a
  guard at its bottom: an overflow is a HardFault instead of silent
  damage. Keep large buffers off the stack.
- **`malloc` returns NULL** instead of panicking, and the heap stops at
  the end of RAM instead of running into the cartridge window. Check
  every allocation.
- **User firmware on a Mega STE** turns the cache off around each send
  (`megaste_cache_off` / `megaste_cache_back`): with the cache on,
  commands never reach the RP. Never step the machine down to 8 MHz.
- **Every m68k module ends with a NOP tail** after
  `include "inc/sidecart_functions.s"`: `even`, eight `nop`s and a
  `<module>_end:` label.
- **Settings**: never remove an entry from an app's defaults table; add
  new ones at the end. The loader reads as many stored entries as there
  are defaults.
- **Downloads**: an `https://` URL in the default build fails with
  `DOWNLOAD_HTTPSNOTBUILT_ERROR` instead of being fetched over plain
  HTTP. Build with `APP_DOWNLOAD_HTTPS=1` to fetch it.

### Command path (ST to RP)

- **Answers at once.** The main loop drains the ROM3 ring on every pass
  and never waits; it used to wait up to 100 ms for Wi-Fi work first.
  Measured on an ST: 25.6 ms to 2.1 ms per command with a 4-byte
  payload, 324 ms to 2.5-3 ms with 1 KB. The parser's silence window is
  50 ms and restarts on every sample, so a frame that spans two drains
  is no longer thrown away.
- **An oversize frame is dropped.** A payload size past the 2 KB buffer
  used to overwrite whatever followed it (on hardware, the Wi-Fi
  driver's state, and the RP hard-faulted). The ST gets no answer, and
  the next command is answered.
- **The ST says hello at every boot.** `main.s` sends `CMD_ST_HELLO`
  until it is answered, then publishes the machine (`_MCH` cookie,
  shared variable 0) and the TOS version (variable 1).
  `chandler_stPresent()` and `chandler_consumeStBoot()` tell the app;
  `[F]irmware` waits for the hello, and an ST reset clears what was
  typed before it.
- **The senders return `d0 = 0` with Z set** on success (since the seed
  check they returned with Z clear). What each send keeps is measured
  and documented: `send_sync` keeps d1-d6, `send_write_sync` d1-d5 and
  a4.
- **The ROM3 ring is 16 KB** (8,192 samples), sized from the largest
  send with its retries. A reader that falls a whole ring behind is
  counted (`commemul_getOverruns()`) and resynchronises; the capture is
  re-armed before its transfer count runs out, so it no longer stops
  after 2^32 samples.
- **Counters.** chandler counts commands answered, dropped, repeated and
  with a bad checksum, and times them. `tools/dev/swd.py counters` reads
  them from a running RP, on a release build too.
- The exit command is held until the ST's menu loop has seen it, and
  commands are answered meanwhile.
- The cartridge image is copied into the window exactly: the last word of
  an odd-length image was dropped, and the rest of the window held an
  earlier app's code. The window is cleared first.
- Every interrupt is masked and cleared before jumping to Booster, so an
  interrupt at the jump can no longer lock the core up.

### m68k framework

- `inc/sidecart_layout.s` holds the window's layout and the command
  channel's constants, shared by `main.s` and `userfw.s`. User firmware
  includes it with the macros and the senders, so it can name the window
  and send commands. Its code must be PC-relative.
- Mega STE: `main.s` turns only the cache off from the start of the
  cartridge until it hands over, and gives back the user's setting. On a
  Mega STE with TOS 2.06 the setup menu and the user firmware at 8 MHz,
  and the command tests at 16 MHz with and without the cache, all pass.
- From md-drives-emulator: a 68030's instruction cache is cleared after
  the senders copy their wait loop (when `COMMAND_SYNC_USE_DSKBUF` is not
  0), and `inc/tos.s` gains `Mfpint` and `Flopver`.
- `programming.md` covers user firmware, what the ST and the RP may
  assume about each other, and the rules for resident trap hooks.

### Setup menu and SELECT

- The menu fits in 40 by 24 and no longer scrolls on every refresh. It
  shows the machine and TOS the ST reported, redrawn when the ST
  publishes them.
- SELECT is watched on core 0 by `select_poll()`, which never blocks; a
  GPIO edge interrupt catches a press made while nothing polls. A short
  press restarts the RP. A press held 10 s is a factory reset: the global
  settings are erased, and Booster clears every app's settings.
- After `[F]irmware` the sentinel keeps the start command, so every ST
  boot runs the user firmware again, as an app's emulation mode would. A
  short SELECT press brings the setup menu back.

### Memory

- The heap stops at the end of RAM, before the cartridge window. With
  `PICO_MALLOC_PANIC=0` a failed allocation returns NULL.
- `PICO_HEAP_SIZE` (32 KB) is the heap the link guarantees: a build
  whose static data leaves less fails to link. Measured peak: 13.1 KB.
- The large buffers are off the stack. The deepest measured use of core
  0's stack went from 7,360 bytes (past its 2 KB and through core 1's
  stack) to 1,696.

### Downloads

- `APP_DOWNLOAD_HTTPS=1` builds HTTP and HTTPS, chosen per URL, with
  mbedTLS and larger lwIP buffers (about 31 KB of static RAM, and an 8 KB
  stack for core 0). The default builds HTTP only, as before. The
  server's certificate is not verified: there is no CA bundle and no
  wall clock.
- `download_poll()` never waits: the body is written 4 KB per call, so
  the ST's commands keep flowing during a download (10 ms each, 17 ms
  over HTTPS, none lost).
- Only a 2xx response reaches the file. Any failure deletes the
  temporary file and says why (`download_getError()`,
  `download_getHttpStatus()`). Redirects are followed, up to 5, and a
  failed hop is retried twice. New error codes are appended, so the
  existing values keep their numbers.
- A URL longer than `DOWNLOAD_URL_SIZE` is refused, never cut. Explicit
  ports work, and a query string no longer ends up in the saved name.

### SD card, settings and network

- SD: the card and SPI lookups are bounded by their own tables, and
  `fatfs-sdk` is pinned to v3.6.2, which releases its locks when a read
  fails. A pulled card now fails at once instead of hanging.
- `FF_FS_TINY` is 1 for both build types.
- The Wi-Fi password is masked in every log.
- Settings: the flash size, offset and number of defaults are checked at
  run time; the `assert()`s they replace were compiled out of every
  build.
- A static IP is validated before use; a bad one leaves DHCP running and
  says why. Wi-Fi power saving stays off after every reconnect. The
  unused scan path is gone. The global defaults match Booster v2.4.1.

### Build and CI

- The build scripts stop at the first failure and leave nothing in
  `dist/`. `RELEASE_DATE` makes two builds of one commit byte-identical.
- Every build carries a build ID (`<sha7>`, `-dirty.<diff7>`, `+https`,
  `+debug`) in flash, and `rp.elf` keeps its symbols.
- mbedTLS is compiled `-Os` whatever the build type: at -O3 every TLS
  handshake failed (`library/gcm.c`).
- CI builds release and debug, HTTP and HTTPS, on every pull request,
  with ARM GNU Toolchain 14.2 and atarist-toolkit-docker v1.2.1. It used
  to be green while every m68k build failed.

### Developer tools (`tools/dev/`)

With a Raspberry Pi Debug Probe attached:

- `console.py` captures the debug console. `flash.sh` builds
  incrementally, flashes and verifies. `swd.py` reads a running RP: the
  ST's screen, the terminal, the shared variables, the heap, the
  counters, the commands in the capture ring, the last crash. On debug
  builds it also types keys and drives the firmware through a mailbox.
- Harnesses with PASS/FAIL and a JSON report: `tools_harness.py` (the
  tools), `st_harness.py` (the command path from the ST's side, with
  `--mste` for a Mega STE's speed and cache), `select_harness.py`,
  `download_harness.py` and `power_cycles.py`.
- `measure_builds.sh` and `stackdepth.py` report flash, RAM, heap and
  worst-case stack depth.

---

## v1.2.1 (2026-05-20) - release

### Sync ack: no false positives on missing hardware

The m68k `send_sync` / `send_sync_write` waiters previously ack'd a
command as soon as `RANDOM_TOKEN == d2` (the token the m68k sent).
That condition also holds when the cartridge is unplugged or the
microfirmware is not running, because the bus returns the same
open-bus / uninitialised value at both `RANDOM_TOKEN_ADDR` and
`RANDOM_TOKEN_SEED_ADDR` — apps would proceed as if the device had
replied.

The waiter now additionally requires `RANDOM_TOKEN_SEED_ADDR` to have
moved away from the value the m68k loaded at request time. The RP
side already writes a strictly-incrementing `incrementalCmdCount` to
the seed slot on every response, so a real reply always advances the
seed; absent hardware leaves it equal to `d2` and the loop runs to
timeout instead.

RP-side `chandler.c` gains a comment documenting the
SEED-must-advance invariant that the m68k waiter depends on.

Thanks to @neilrackett (PR #5) for the fix.

---

## v1.2.0 (2026-04-28) - release

### Shared 64 KB region rearranged

Single source-of-truth layout for the region mirrored at m68k
`$FA0000` / RP `0x20030000`. Cartridge code lives in the first 8 KB,
metadata block sits just above it, and the framebuffer moves to the
top so app data fills one contiguous 48 KB arena.

| m68k addr | Region                                       |
| --------- | -------------------------------------------- |
| `$FA0000` | CARTRIDGE (max 8 KB, build.sh-enforced)      |
| `$FA2000` | sentinel + random token + 60 shared vars     |
| `$FA2100` | TRANSTABLE (512 B high-res mask table)       |
| `$FA2300` | APP_FREE (~48 KB)                            |
| `$FAE0C0` | FRAMEBUFFER (8000 B)                         |

Reference offsets via the constants in `rp/src/include/chandler.h`
and `target/atarist/src/main.s`. Apps that hard-coded the old
addresses (`$FA8000` framebuffer, `$FAF000` random token) must
migrate.

### User firmware module

New per-module split via `target/atarist/src/userfw.ld`:
2 KB for `main.s` + 6 KB for the new `userfw.s` (entry at
`USERFW = $FA0800`). Pattern mirrors md-drives-emulator's
`gemdrive.ld`.

Launch path: RP terminal menu `[F]irmware` → `CMD_START = 4` on the
cartridge sentinel → `rom_function: jmp USERFW`. Default `userfw.s`
is a Cconws demo that clears the screen and prints
`Example firmware load...`.

---

## v1.1.0 (2026-04-27) - release

Architectural port of the framework improvements introduced in
md-drives-emulator. Apps derived from previous versions of this template
will need to migrate (see "Breaking changes" below).

### Memory layout
- RAM grown from 128 KB to 192 KB.
- ROM_IN_RAM reduced from 128 KB @ `0x20020000` to 64 KB @ `0x20030000`.
- Result: 64 KB of additional general-purpose RAM available to apps.

### ROM4 read engine (cartridge data path)
- Single-bank 64 KB ROM (ROM_BANKS 2 → 1). ROM3 is no longer a data
  bank; it is now used exclusively as the command channel.
- PIO program rewritten: waits directly on `ROM4_GPIO`, captures 16
  bits of address, two-channel chained DMA serves reads with no CPU
  or IRQ involvement.
- `ROMEMUL_BUS_BITS` 17 → 16; `FLASH_ROM3_LOAD_OFFSET` removed.

### ROM3 command channel — new (`commemul`)
- Dedicated PIO state machine on `ROM3_GPIO` captures every ROM3
  access into a 32 KB ring buffer via DMA in ring mode (no IRQ).
- `commemul_poll(callback)` drains the ring lock-free using
  `dma_hw->ch[ch].transfer_count` to derive the producer index.

### Command dispatcher — new (`chandler`)
- Polled command parser/dispatcher. `chandler_loop()` calls
  `commemul_poll`, parses via `tprotocol_parse`, and dispatches each
  command to a registered callback list.
- Apps register handlers with `chandler_addCB(callback)`.
- Replaces the previous `DMA_IRQ_1`-driven snoop in `term.c`.

### Terminal
- Removed `term_dma_irq_handler_lookup`. Terminal commands are now
  delivered through `term_command_cb`, which is registered with
  `chandler_addCB` during emulation startup.

### Orchestration (emul.c)
- Boot now calls
  `init_romemul(false); commemul_init(); chandler_init();
  chandler_addCB(term_command_cb);`.
- Main loop drains commands via `chandler_loop()` before `term_loop()`.
- WiFi polling callback drains both, so commands sent during the
  multi-second WiFi connect window are not dropped.

### m68k framework fixes
- `inc/tos.s`: fix `endmv` → `endm` typo in the `pchar2` macro.
- `inc/sidecart_functions.s`: rename transient `d0` → `d4` in the
  `_write_to_sidecart_*` loops. `d0` is the sync command reply
  register; reusing it mid-write clobbered the reply slot for any
  app that issued payload writes.
- New `COMMAND_WRITE_TIMEOUT` (defaults to `COMMAND_TIMEOUT`) used by
  `_start_sync_write_code_in_stack`, so apps can extend the write
  timeout for large payloads without affecting read-command timing.

### Breaking changes for downstream apps
- `init_romemul(IRQInterceptionCallback, IRQInterceptionCallback,
  bool)` → `init_romemul(bool)`.
- Removed: `dma_setResponseCB`, `romemul_getLookupDataRomDmaChannel`,
  `dma_irqHandlerLookup`, `dma_irqHandlerAddress`, the
  `IRQInterceptionCallback` typedef.
- `tprotocol`: `TransmissionProtocol.payload` is now `uint16_t[/2]`
  (was `unsigned char[]`). Static parser state is now extern; the
  template provides `tprotocol.c` defining the externs.
- `term.h`: `ADDRESS_HIGH_BIT` and the `ROM3_GPIO` define removed.

### Build
- Added `chandler.c`, `commemul.c` to `rp/src/CMakeLists.txt` sources.
- Added `pico_generate_pio_header` for `commemul.pio`.

---

## v0.0.3 (2025-07-01) - release
- First version

---
