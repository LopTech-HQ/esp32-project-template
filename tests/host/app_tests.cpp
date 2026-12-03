// Host tests for App: it counts the boot at init, and keeps going when the boot counter fails.
#include <cstdint>
#include <memory>
#include <optional>

#include "app/app.hpp"
#include "boot_counter/boot_counter_if.hpp"

#include "logger_capture.hpp"
#include "unity.h"

namespace
{
class MockBootCounter : public BootCounterIf
{
public:
    std::optional<uint32_t> result;
    int calls = 0;

    std::optional<uint32_t> countBoot() override
    {
        ++calls;
        return result;
    }
};
} // namespace

void setUp(void)
{
    logger_capture::clear();
}

void tearDown(void)
{
}

void test_init_counts_the_boot_and_logs_it(void)
{
    auto counter = std::make_shared<MockBootCounter>();
    counter->result = 7;
    App app(counter);

    app.init();

    TEST_ASSERT_EQUAL(2, counter->calls);
    TEST_ASSERT_TRUE(logger_capture::contains("I App: Boot count: 7"));
    TEST_ASSERT_TRUE(logger_capture::contains("I App: Application initialised."));
}

void test_init_keeps_going_when_the_boot_counter_fails(void)
{
    auto counter = std::make_shared<MockBootCounter>();
    counter->result = std::nullopt;
    App app(counter);

    app.init();
    app.run();

    TEST_ASSERT_EQUAL(1, counter->calls);
    TEST_ASSERT_TRUE(logger_capture::contains("W App: Boot counter unavailable, continuing without it."));
    TEST_ASSERT_FALSE(logger_capture::contains("Boot count:"));
    TEST_ASSERT_TRUE(logger_capture::contains("I App: Application running."));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_init_counts_the_boot_and_logs_it);
    RUN_TEST(test_init_keeps_going_when_the_boot_counter_fails);
    return UNITY_END();
}
