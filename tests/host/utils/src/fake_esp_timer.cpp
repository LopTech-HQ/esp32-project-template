/**
 * @file
 * @brief Fake esp_timer for host tests
 *
 * Implements the shim esp_timer.h on a clock that only moves when a test calls fake_esp_timer::advance_us().
 * Linked into every add_unit_test() target.
 */

#include "fake_esp_timer.hpp"

#include <algorithm>
#include <vector>

#include "esp_timer.h"

struct esp_timer
{
    esp_timer_cb_t callback;
    void *arg;
    int64_t deadlineUs;
    uint64_t periodUs;
    uint64_t armOrder;
    bool active;
};

namespace
{

int64_t g_nowUs = 0;
uint64_t g_nextArmOrder = 0;
std::vector<esp_timer *> g_timers;

bool known(esp_timer_handle_t timer)
{
    return timer != nullptr && std::find(g_timers.begin(), g_timers.end(), timer) != g_timers.end();
}

void arm(esp_timer_handle_t timer, uint64_t timeoutUs, uint64_t periodUs)
{
    timer->deadlineUs = g_nowUs + static_cast<int64_t>(timeoutUs);
    timer->periodUs = periodUs;
    timer->armOrder = g_nextArmOrder++;
    timer->active = true;
}

/// The running timer due first by target (earliest deadline, then the one armed first), or nullptr.
esp_timer *nextDue(int64_t targetUs)
{
    esp_timer *next = nullptr;
    for (esp_timer *timer : g_timers)
    {
        if (!timer->active || timer->deadlineUs > targetUs)
        {
            continue;
        }
        if (next == nullptr || timer->deadlineUs < next->deadlineUs ||
            (timer->deadlineUs == next->deadlineUs && timer->armOrder < next->armOrder))
        {
            next = timer;
        }
    }
    return next;
}

} // namespace

extern "C" esp_err_t esp_timer_create(const esp_timer_create_args_t *create_args,
                                      esp_timer_handle_t *out_handle)
{
    if (create_args == nullptr || create_args->callback == nullptr || out_handle == nullptr)
    {
        return ESP_ERR_INVALID_ARG;
    }
    auto *timer = new esp_timer{create_args->callback, create_args->arg, 0, 0, 0, false};
    g_timers.push_back(timer);
    *out_handle = timer;
    return ESP_OK;
}

extern "C" esp_err_t esp_timer_start_once(esp_timer_handle_t timer, uint64_t timeout_us)
{
    if (!known(timer))
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (timer->active)
    {
        return ESP_ERR_INVALID_STATE;
    }
    arm(timer, timeout_us, 0);
    return ESP_OK;
}

extern "C" esp_err_t esp_timer_start_periodic(esp_timer_handle_t timer, uint64_t period)
{
    if (!known(timer) || period == 0)
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (timer->active)
    {
        return ESP_ERR_INVALID_STATE;
    }
    arm(timer, period, period);
    return ESP_OK;
}

extern "C" esp_err_t esp_timer_restart(esp_timer_handle_t timer, uint64_t timeout_us)
{
    if (!known(timer))
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (!timer->active)
    {
        return ESP_ERR_INVALID_STATE;
    }
    const bool periodic = timer->periodUs != 0;
    if (periodic && timeout_us == 0)
    {
        return ESP_ERR_INVALID_ARG;
    }
    arm(timer, timeout_us, periodic ? timeout_us : 0);
    return ESP_OK;
}

extern "C" esp_err_t esp_timer_stop(esp_timer_handle_t timer)
{
    if (!known(timer))
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (!timer->active)
    {
        return ESP_ERR_INVALID_STATE;
    }
    timer->active = false;
    return ESP_OK;
}

extern "C" esp_err_t esp_timer_delete(esp_timer_handle_t timer)
{
    if (!known(timer))
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (timer->active)
    {
        return ESP_ERR_INVALID_STATE;
    }
    g_timers.erase(std::find(g_timers.begin(), g_timers.end(), timer));
    delete timer;
    return ESP_OK;
}

extern "C" int64_t esp_timer_get_time(void)
{
    return g_nowUs;
}

extern "C" bool esp_timer_is_active(esp_timer_handle_t timer)
{
    return known(timer) && timer->active;
}

namespace fake_esp_timer
{

void reset()
{
    for (esp_timer *timer : g_timers)
    {
        delete timer;
    }
    g_timers.clear();
    g_nowUs = 0;
    g_nextArmOrder = 0;
}

void advance_us(int64_t us)
{
    const int64_t targetUs = g_nowUs + us;
    // A callback may start, stop or delete timers, so look again after every one.
    while (esp_timer *timer = nextDue(targetUs))
    {
        g_nowUs = timer->deadlineUs;
        if (timer->periodUs != 0)
        {
            timer->deadlineUs += static_cast<int64_t>(timer->periodUs);
            timer->armOrder = g_nextArmOrder++;
        }
        else
        {
            timer->active = false;
        }
        timer->callback(timer->arg);
    }
    g_nowUs = targetUs;
}

void advance_ms(int64_t ms)
{
    advance_us(ms * 1000);
}

int64_t now_us()
{
    return g_nowUs;
}

size_t active_count()
{
    return static_cast<size_t>(std::count_if(g_timers.begin(), g_timers.end(),
                                             [](const esp_timer *timer) { return timer->active; }));
}

} // namespace fake_esp_timer
