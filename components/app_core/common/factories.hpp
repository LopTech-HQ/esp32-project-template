#ifndef COMPONENTS_APP_CORE_COMMON_FACTORIES_HPP_
#define COMPONENTS_APP_CORE_COMMON_FACTORIES_HPP_

#include <memory>

// TEMPLATE-EXAMPLE-BEGIN boot_counter
#include "boot_counter/boot_counter_if.hpp"

// TEMPLATE-EXAMPLE-END boot_counter
// Factories for the modules a device test may replace (docs/standards/testing-strategy.md,
// "Fault injection"). main.cpp defines each one as a weak function that returns the real module. A test-only
// component (tests/fault_injection) may define the same function to return a faulty one, and the linker then
// takes that one. Add a factory only for a module a device test must replace; every other module stays a
// plain std::make_shared in main.cpp.

// TEMPLATE-EXAMPLE-BEGIN boot_counter
std::shared_ptr<BootCounterIf> makeBootCounter();

// TEMPLATE-EXAMPLE-END boot_counter
#endif // COMPONENTS_APP_CORE_COMMON_FACTORIES_HPP_
