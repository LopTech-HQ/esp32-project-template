// Link-time override (docs/standards/testing-strategy.md, "Fault injection"): defines makeBootCounter() for
// real, so the linker takes it over main.cpp's weak one, and returns a boot counter that always fails. Built
// only with CONFIG_TEST_HOOK_FAULT_BOOT_COUNTER.
#include <memory>
#include <optional>
#include <string_view>

#include "boot_counter/boot_counter_if.hpp"
#include "common/factories.hpp"
#include "logger/logger.hpp"

namespace fault_injection
{

class FailingBootCounter : public BootCounterIf
{
public:
    FailingBootCounter() = default;

    FailingBootCounter(const FailingBootCounter &) = delete;
    FailingBootCounter &operator=(const FailingBootCounter &) = delete;
    FailingBootCounter(FailingBootCounter &&) = delete;
    FailingBootCounter &operator=(FailingBootCounter &&) = delete;

    ~FailingBootCounter() override = default;

    std::optional<uint32_t> countBoot() override
    {
        logger::warn(TAG, "Boot counter fails on purpose (CONFIG_TEST_HOOK_FAULT_BOOT_COUNTER).");
        return std::nullopt;
    }

private:
    static constexpr std::string_view TAG = "FaultInjection";
};

} // namespace fault_injection

std::shared_ptr<BootCounterIf> makeBootCounter()
{
    return std::make_shared<fault_injection::FailingBootCounter>();
}
