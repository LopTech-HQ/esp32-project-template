#ifndef TESTS_HOST_UTILS_INCLUDE_FAKE_ESP_TIMER_HPP_
#define TESTS_HOST_UTILS_INCLUDE_FAKE_ESP_TIMER_HPP_

#include <cstddef>
#include <cstdint>

/**
 * @file
 * @brief Test control of the fake esp_timer clock
 *
 * The shim esp_timer.h (tests/host/shims) runs on a fake clock that only moves when a test advances it.
 * Advancing fires every timer that falls due, in time order, on the test's thread, so a timeout test never
 * sleeps. Call reset() in setUp(): it deletes every timer and sets the clock back to 0.
 */
namespace fake_esp_timer
{

void reset();

/// @brief Moves the clock forward and runs the callback of every timer due on the way.
void advance_us(int64_t us);

void advance_ms(int64_t ms);

int64_t now_us();

/// @brief Number of timers that are running.
size_t active_count();

} // namespace fake_esp_timer

#endif // TESTS_HOST_UTILS_INCLUDE_FAKE_ESP_TIMER_HPP_
