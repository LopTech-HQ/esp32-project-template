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
