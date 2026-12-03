// Host tests for App: init and run, with a mock for each dependency.
// TEMPLATE-EXAMPLE-BEGIN boot_counter
#include <cstdint>
#include <memory>
#include <optional>

// TEMPLATE-EXAMPLE-END boot_counter
#include "app/app.hpp"
// TEMPLATE-EXAMPLE-BEGIN boot_counter
#include "boot_counter/boot_counter_if.hpp"
// TEMPLATE-EXAMPLE-END boot_counter

#include "logger_capture.hpp"
#include "unity.h"

// TEMPLATE-EXAMPLE-BEGIN boot_counter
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

// TEMPLATE-EXAMPLE-END boot_counter
void setUp(void)
{
    logger_capture::clear();
}

void tearDown(void)
{
}

// TEMPLATE-EXAMPLE-BEGIN boot_counter
void test_init_counts_the_boot_and_logs_it(void)
{
    auto counter = std::make_shared<MockBootCounter>();
    counter->result = 7;
    App app(counter);

    app.init();

    TEST_ASSERT_EQUAL(1, counter->calls);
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
// TEMPLATE-EXAMPLE-ELSE boot_counter
// void test_init_and_run_log_their_progress(void)
// {
//     App app;
//
//     app.init();
//     app.run();
//
//     TEST_ASSERT_TRUE(logger_capture::contains("I App: Application initialised."));
//     TEST_ASSERT_TRUE(logger_capture::contains("I App: Application running."));
// }
// TEMPLATE-EXAMPLE-END boot_counter

int main(void)
{
    UNITY_BEGIN();
    // TEMPLATE-EXAMPLE-BEGIN boot_counter
    RUN_TEST(test_init_counts_the_boot_and_logs_it);
    RUN_TEST(test_init_keeps_going_when_the_boot_counter_fails);
    // TEMPLATE-EXAMPLE-ELSE boot_counter
    // RUN_TEST(test_init_and_run_log_their_progress);
    // TEMPLATE-EXAMPLE-END boot_counter
    return UNITY_END();
}
