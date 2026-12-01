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

## Releases

**Release build**: The image `build_release.sh --type release` builds from a tagged commit with the release
overlay (secure boot, flash encryption). The only build whose image reports a plain version. _Avoid_:
production build, prod build

**Dev build**: Any firmware build that is not a release build. Its image reports `<version>-dev+<git sha>`.
_Avoid_: debug build, test build

**Release check**: `scripts/check_release_version.py`, which refuses a release unless the tag on HEAD,
`version.txt` and `CHANGELOG.md` agree. _Avoid_: release gate
