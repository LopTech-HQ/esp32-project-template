#ifndef COMPONENTS_APP_CORE_COMMON_FACTORIES_HPP_
#define COMPONENTS_APP_CORE_COMMON_FACTORIES_HPP_

#include <memory>

#include "boot_counter/boot_counter_if.hpp"

// Factories for the modules a device test may replace (docs/skills/testing-strategy.md, "Fault injection").
// main.cpp defines each one as a weak function that returns the real module. A test-only component
// (tests/fault_injection) may define the same function to return a faulty one, and the linker then takes that
// one. Add a factory only for a module a device test must replace; every other module stays a plain
// std::make_shared in main.cpp.

std::shared_ptr<BootCounterIf> makeBootCounter();

#endif // COMPONENTS_APP_CORE_COMMON_FACTORIES_HPP_
