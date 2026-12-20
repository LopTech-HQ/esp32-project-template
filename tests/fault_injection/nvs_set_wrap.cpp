// Linker wrap (docs/standards/testing-strategy.md, "Fault injection"): the component links the firmware with
// -Wl,--wrap=nvs_set_u32, so every call to nvs_set_u32() lands in __wrap_nvs_set_u32() below and fails.
// __real_nvs_set_u32() would still reach the original. Built only with CONFIG_TEST_HOOK_FAULT_NVS_SET.
#include <string>
#include <string_view>

#include "logger/logger.hpp"

#include "nvs.h"

namespace fault_injection
{

// Kept out of line, so the release check (scripts/release/build_release.sh) finds the fault_injection
// namespace in an ELF that has this fault.
__attribute__((noinline)) esp_err_t failNvsSet(const char *key)
{
    static constexpr std::string_view TAG = "FaultInjection";
    logger::warn(TAG,
                 std::string("nvs_set_u32() fails on purpose (CONFIG_TEST_HOOK_FAULT_NVS_SET), key: ") + key);
    return ESP_FAIL;
}

} // namespace fault_injection

extern "C" esp_err_t __wrap_nvs_set_u32(nvs_handle_t handle, const char *key, uint32_t value)
{
    (void) handle;
    (void) value;
    return fault_injection::failNvsSet(key);
}
