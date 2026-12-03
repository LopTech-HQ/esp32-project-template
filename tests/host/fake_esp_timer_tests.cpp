/**
 * @file
 * @brief Host tests for the fake esp_timer clock (tests/host/shims/esp_timer.h)
 *
 * Shows the pattern for code with timeouts: arm a timer, advance the fake clock, and check what fired. No
 * test sleeps.
 */

#include <cstdint>
#include <vector>

#include "esp_timer.h"
#include "fake_esp_timer.hpp"
#include "unity.h"

namespace
{

std::vector<int64_t> g_firedAtUs;

void recordFire(void *)
{
    g_firedAtUs.push_back(esp_timer_get_time());
}

esp_timer_handle_t makeTimer(esp_timer_cb_t callback = recordFire, void *arg = nullptr)
{
    esp_timer_create_args_t args = {};
    args.callback = callback;
    args.arg = arg;
    args.name = "test";
    esp_timer_handle_t timer = nullptr;
    TEST_ASSERT_EQUAL(ESP_OK, esp_timer_create(&args, &timer));
    return timer;
}

} // namespace

void setUp(void)
{
    fake_esp_timer::reset();
    g_firedAtUs.clear();
}

void tearDown(void)
{
}

void test_clock_moves_only_when_advanced(void)
{
    TEST_ASSERT_EQUAL_INT64(0, esp_timer_get_time());
    fake_esp_timer::advance_ms(250);
    TEST_ASSERT_EQUAL_INT64(250000, esp_timer_get_time());
}

void test_one_shot_timeout_fires_once_at_its_deadline(void)
{
    esp_timer_handle_t timer = makeTimer();
    TEST_ASSERT_EQUAL(ESP_OK, esp_timer_start_once(timer, 5000));

    fake_esp_timer::advance_us(4999);
    TEST_ASSERT_EQUAL(0, g_firedAtUs.size());
    TEST_ASSERT_TRUE(esp_timer_is_active(timer));

    fake_esp_timer::advance_us(1);
    TEST_ASSERT_EQUAL(1, g_firedAtUs.size());
    TEST_ASSERT_EQUAL_INT64(5000, g_firedAtUs[0]);
    TEST_ASSERT_FALSE(esp_timer_is_active(timer));

    fake_esp_timer::advance_ms(100);
    TEST_ASSERT_EQUAL(1, g_firedAtUs.size());
}

void test_periodic_timer_fires_every_period(void)
{
    esp_timer_handle_t timer = makeTimer();
    TEST_ASSERT_EQUAL(ESP_OK, esp_timer_start_periodic(timer, 1000));

    fake_esp_timer::advance_us(3500);
    TEST_ASSERT_EQUAL(3, g_firedAtUs.size());
    TEST_ASSERT_EQUAL_INT64(1000, g_firedAtUs[0]);
    TEST_ASSERT_EQUAL_INT64(3000, g_firedAtUs[2]);
    TEST_ASSERT_EQUAL_INT64(3500, esp_timer_get_time());
}

void test_stopped_timer_does_not_fire(void)
{
    esp_timer_handle_t timer = makeTimer();
    TEST_ASSERT_EQUAL(ESP_OK, esp_timer_start_once(timer, 1000));
    TEST_ASSERT_EQUAL(ESP_OK, esp_timer_stop(timer));

    fake_esp_timer::advance_ms(10);
    TEST_ASSERT_EQUAL(0, g_firedAtUs.size());
    TEST_ASSERT_EQUAL(0, fake_esp_timer::active_count());
}

void test_timers_fire_in_deadline_order(void)
{
    std::vector<int> order;
    auto first = [](void *arg) { static_cast<std::vector<int> *>(arg)->push_back(1); };
    auto second = [](void *arg) { static_cast<std::vector<int> *>(arg)->push_back(2); };
    esp_timer_handle_t late = makeTimer(second, &order);
    esp_timer_handle_t early = makeTimer(first, &order);
    TEST_ASSERT_EQUAL(ESP_OK, esp_timer_start_once(late, 2000));
    TEST_ASSERT_EQUAL(ESP_OK, esp_timer_start_once(early, 1000));

    fake_esp_timer::advance_ms(5);
    TEST_ASSERT_EQUAL(2, order.size());
    TEST_ASSERT_EQUAL(1, order[0]);
    TEST_ASSERT_EQUAL(2, order[1]);
}

void test_callback_can_rearm_its_own_timer(void)
{
    static esp_timer_handle_t s_timer = nullptr;
    auto rearm = [](void *) {
        g_firedAtUs.push_back(esp_timer_get_time());
        if (g_firedAtUs.size() < 3)
        {
            esp_timer_start_once(s_timer, 100);
        }
    };
    s_timer = makeTimer(rearm);
    TEST_ASSERT_EQUAL(ESP_OK, esp_timer_start_once(s_timer, 100));

    fake_esp_timer::advance_ms(1);
    TEST_ASSERT_EQUAL(3, g_firedAtUs.size());
    TEST_ASSERT_EQUAL_INT64(300, g_firedAtUs[2]);
}

void test_api_returns_the_esp_idf_error_codes(void)
{
    esp_timer_handle_t timer = makeTimer();
    TEST_ASSERT_EQUAL(ESP_ERR_INVALID_STATE, esp_timer_stop(timer));
    TEST_ASSERT_EQUAL(ESP_ERR_INVALID_STATE, esp_timer_restart(timer, 10));
    TEST_ASSERT_EQUAL(ESP_ERR_INVALID_ARG, esp_timer_start_periodic(timer, 0));
    TEST_ASSERT_EQUAL(ESP_OK, esp_timer_start_once(timer, 10));
    TEST_ASSERT_EQUAL(ESP_ERR_INVALID_STATE, esp_timer_start_once(timer, 10));
    TEST_ASSERT_EQUAL(ESP_ERR_INVALID_STATE, esp_timer_delete(timer));
    TEST_ASSERT_EQUAL(ESP_OK, esp_timer_stop(timer));
    TEST_ASSERT_EQUAL(ESP_OK, esp_timer_delete(timer));

    esp_timer_create_args_t noCallback = {};
    esp_timer_handle_t unused = nullptr;
    TEST_ASSERT_EQUAL(ESP_ERR_INVALID_ARG, esp_timer_create(&noCallback, &unused));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_clock_moves_only_when_advanced);
    RUN_TEST(test_one_shot_timeout_fires_once_at_its_deadline);
    RUN_TEST(test_periodic_timer_fires_every_period);
    RUN_TEST(test_stopped_timer_does_not_fire);
    RUN_TEST(test_timers_fire_in_deadline_order);
    RUN_TEST(test_callback_can_rearm_its_own_timer);
    RUN_TEST(test_api_returns_the_esp_idf_error_codes);
    return UNITY_END();
}
