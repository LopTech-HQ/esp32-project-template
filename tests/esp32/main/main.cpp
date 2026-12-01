#include "unity.h"

// ─── On-target test app entry point ───────────────────────────────────────────
//
// Runs every test registered with TEST_CASE (one <module>_tests.cpp per module in this directory) once, in
// one boot, and prints the Unity summary the runner reads:
//
//   N Tests M Failures K Ignored
//
// unity_run_all_tests() does not print the summary itself, so UNITY_BEGIN/UNITY_END wrap it.
// ──────────────────────────────────────────────────────────────────────────────

extern "C" void app_main(void)
{
    UNITY_BEGIN();
    unity_run_all_tests();
    UNITY_END();
}
