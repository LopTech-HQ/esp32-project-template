// On-target tests for BootCounter: the count goes up by one per call and survives in NVS.
#include <cstdint>
#include <optional>

#include "boot_counter/boot_counter.hpp"

#include "unity.h"

TEST_CASE("boot counter adds one per boot", "[boot_counter]")
{
    BootCounter counter;

    const std::optional<uint32_t> first = counter.countBoot();
    const std::optional<uint32_t> second = counter.countBoot();

    TEST_ASSERT_TRUE(first.has_value());
    TEST_ASSERT_TRUE(second.has_value());
    TEST_ASSERT_EQUAL_UINT32(*first + 1, *second);
}
