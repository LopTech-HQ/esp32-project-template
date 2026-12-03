#include <cstdlib>
#include <memory>

#include "app/app.hpp"
// TEMPLATE-EXAMPLE-BEGIN boot_counter
#include "boot_counter/boot_counter.hpp"
#include "common/factories.hpp"
// TEMPLATE-EXAMPLE-END boot_counter

#include "sdkconfig.h"

/**
 * @file
 * @brief Composition Root
 *
 * This is the only place in the codebase that knows about concrete
 * implementations. All other code depends on abstract interfaces: each
 * module's <module>_if.hpp and the shared contracts in common/ (app_core).
 *
 * Wiring steps:
 *   1. Instantiate ESP-IDF wrapper components (concrete implementations)
 *   2. Create inter-task queues
 *   3. Pass everything into business-logic components via constructor injection
 *   4. Hand off to App::init() and App::run()
 *
 * TODO: Replace with your actual component wiring.
 */

// TEMPLATE-EXAMPLE-BEGIN boot_counter
// Weak, so a test-only component can replace it (common/factories.hpp, tests/fault_injection).
__attribute__((weak)) std::shared_ptr<BootCounterIf> makeBootCounter()
{
    return std::make_shared<BootCounter>();
}

// TEMPLATE-EXAMPLE-END boot_counter
namespace
{
#if CONFIG_TEST_HOOK_CRASH_AT_BOOT
// Test hook, e2e crash image only (sdkconfig.release pins it off): aborts from a named function, so the crash
// test can find this name in the decoded core dump.
[[noreturn]] __attribute__((noinline)) void testHookCrashAtBoot()
{
    std::abort();
}
#endif
} // namespace

extern "C" void app_main()
{
    // TODO: Instantiate concrete ESP-IDF wrapper components, e.g.:
    //   auto gpio  = std::make_shared<GpioHandler>(...);
    //   auto queue = std::make_shared<RtosQueue<MyCommand>>(10);

    // TODO: Instantiate business-logic components with injected deps, e.g.:
    //   auto manager = std::make_shared<MyManager>(gpio, queue);

    // TODO: Pass your components into App, e.g. std::make_unique<App>(manager).
    // TEMPLATE-EXAMPLE-BEGIN boot_counter
    auto app = std::make_unique<App>(makeBootCounter());
    // TEMPLATE-EXAMPLE-ELSE boot_counter
    // auto app = std::make_unique<App>();
    // TEMPLATE-EXAMPLE-END boot_counter
    app->init();

#if CONFIG_TEST_HOOK_CRASH_AT_BOOT
    testHookCrashAtBoot();
#endif

    app->run();
}
