#ifndef TESTS_HOST_SHIMS_SDKCONFIG_H_
#define TESTS_HOST_SHIMS_SDKCONFIG_H_

/**
 * @file
 * @brief Host shim for the generated sdkconfig.h
 *
 * Defaults for the Kconfig options production code reads (components/app_core/Kconfig.projbuild). Each one is
 * wrapped in #ifndef, so a test overrides a single option with DEFINES in add_unit_test(), for example
 * DEFINES CONFIG_HARDWARE_PLATFORM_NAME="\"test\"". As in the real sdkconfig.h, a bool option that is off is
 * not defined at all: the CONFIG_TEST_HOOK_* options are off here, and a test turns one on with
 * DEFINES CONFIG_TEST_HOOK_<NAME>=1. Add an option here when production code starts to read it.
 */

#ifndef CONFIG_HARDWARE_PLATFORM_NAME
#define CONFIG_HARDWARE_PLATFORM_NAME "ESP32-S3"
#endif

#endif // TESTS_HOST_SHIMS_SDKCONFIG_H_
