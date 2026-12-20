# ESP-IDF Project Template

A starting point for ESP-IDF C++ firmware: architecture rules, test tiers, build configuration and agent
setup.

## Testing

**On-target test**: A test of one component against real ESP-IDF and real hardware, run inside the on-target
test app. It does not depend on the production flash layout. _Avoid_: hardware test, integration test

**On-target test app**: The separate firmware image that runs all on-target tests and reports one Unity
summary over serial. _Avoid_: test project, aggregator, test firmware

**E2E test**: A test of the whole production firmware image through its external interfaces, on the real flash
layout or a deliberate variant of it. _Avoid_: system test, HIL test

**E2E suite**: A folder in `tests/e2e/suites/` with its tests and overlays, run by `tests/e2e/run_e2e.sh`.
Board only unless its tests carry the `qemu` marker. _Avoid_: test group

**Fault injection**: Forcing a failure in a test build to check the firmware's recovery, from the test-only
component `tests/fault_injection/`: a link-time override of a module's factory, or a linker wrap of a C
function. Never in production modules or release images. _Avoid_: mocking (that is host tests)

**Suite image**: One firmware build of an e2e suite: the default image, or an extra one from
`sdkconfig.<image>`. A test picks it with `@pytest.mark.image`. _Avoid_: variant, flavour

## Releases

**Release build**: The image `build_release.sh --type release` builds from a tagged commit with the release
overlay (secure boot, flash encryption). The only build whose image reports a plain version. _Avoid_:
production build, prod build

**Dev build**: Any firmware build that is not a release build. Its image reports `<version>-dev+<git sha>`.
_Avoid_: debug build

**Test build**: A dev build of the production firmware with the root `sdkconfig.test` (`-D TEST=ON`), so its
test hooks are on. Built in `build_test/` for e2e tests and fault injection. Not the on-target test app.
_Avoid_: debug build

**Release check**: `scripts/release/check_release_version.py`, which refuses a release unless the tag on HEAD,
`version.txt` and `CHANGELOG.md` agree. _Avoid_: release gate

## Security

**Locked unit**: A unit that has booted a release build once. Its first boot burned the security eFuses and
encrypted the flash, and none of that can be undone. _Avoid_: secured device, fused board

**Spare board**: A board given up to test a release build: it becomes a locked unit and is never used for
development again. Every irreversible step is done on one first. _Avoid_: test board, sacrificial board

**Secure download mode**: What download mode becomes on a locked unit: flash write and `get_security_info`
still work, and reading flash, eFuses, RAM and registers is refused. _Avoid_: SDM, locked bootloader

**eFuse file**: The file that holds the eFuses of the emulated chip in QEMU, made and changed with
`scripts/dev/qemu_efuse.py`. _Avoid_: eFuse image, eFuse dump

## Configuration

**Overlay chain**: The ordered list of sdkconfig files a build is generated from: `sdkconfig.defaults`, the
board file, then `sdkconfig.test` and a suite overlay, or `sdkconfig.release`. A later file wins. _Avoid_:
config stack, sdkconfig layers

**Board file**: `boards/<board>.defaults`, the overlay that holds the chip, the flash size and the PSRAM
settings of one hardware board. _Avoid_: target file, hardware config

**Test hook**: A `CONFIG_TEST_HOOK_*` option that compiles test-only code into the firmware. Off by default,
on in a test build, and a release build fails when one is on. _Avoid_: debug flag, test flag

**Drift**: A difference between a build folder's `sdkconfig` and a clean config generated from its overlay
chain, such as a value changed in menuconfig. _Avoid_: config mismatch

## Parts

**Part skill**: A skill in `.agents/skills/part-<name>/` that holds what the firmware needs from one part's
datasheet and errata, every fact cited by PDF page, table, figure or section, and a verbatim quote, and
checked by `scripts/dev/datasheet.py`. Made with `/datasheet-to-part-skill`. _Avoid_: datasheet summary, part
notes

**Source pin**: The URL, revision and SHA-256 of a datasheet or errata PDF a part skill cites, in its
`references/facts.json`. The check refuses a PDF whose SHA-256 differs. _Avoid_: pin alone (a GPIO pin),
datasheet version
