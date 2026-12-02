#ifndef COMPONENTS_APP_CORE_BOOT_COUNTER_BOOT_COUNTER_HPP_
#define COMPONENTS_APP_CORE_BOOT_COUNTER_BOOT_COUNTER_HPP_

#include <string_view>

#include "boot_counter/boot_counter_if.hpp"

// Example module: keeps the boot count in NVS (namespace "boot", key "count").
class BootCounter : public BootCounterIf
{
public:
    BootCounter() = default;

    BootCounter(const BootCounter &) = delete;
    BootCounter &operator=(const BootCounter &) = delete;
    BootCounter(BootCounter &&) = delete;
    BootCounter &operator=(BootCounter &&) = delete;

    ~BootCounter() override = default;

    std::optional<uint32_t> countBoot() override;

private:
    static constexpr std::string_view TAG = "BootCounter";
};

#endif // COMPONENTS_APP_CORE_BOOT_COUNTER_BOOT_COUNTER_HPP_
