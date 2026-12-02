#ifndef COMPONENTS_APP_CORE_BOOT_COUNTER_BOOT_COUNTER_IF_HPP_
#define COMPONENTS_APP_CORE_BOOT_COUNTER_BOOT_COUNTER_IF_HPP_

#include <cstdint>
#include <optional>

// Example module, to replace with your own: counts how often the device has booted. The fault-injection
// example (tests/fault_injection) makes it fail, to show App recovering.
class BootCounterIf
{
public:
    virtual ~BootCounterIf() = default;

    /// @brief Count this boot: read the stored count, add one and store it.
    /// @return The new count, or std::nullopt when the count could not be read or stored.
    virtual std::optional<uint32_t> countBoot() = 0;
};

#endif // COMPONENTS_APP_CORE_BOOT_COUNTER_BOOT_COUNTER_IF_HPP_
