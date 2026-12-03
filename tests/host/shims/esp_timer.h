#ifndef TESTS_HOST_SHIMS_ESP_TIMER_H_
#define TESTS_HOST_SHIMS_ESP_TIMER_H_

/**
 * @file
 * @brief Host shim for ESP-IDF's esp_timer.h
 *
 * The timer API production code uses, with ESP-IDF v5.5's types and return codes. The implementation is a
 * fake clock (tests/host/utils/src/fake_esp_timer.cpp): time stands still until a test advances it with
 * fake_esp_timer::advance_us() or advance_ms(), and every timer that falls due then runs its callback, in
 * time order, on the test's thread. Only add_unit_test() targets see this folder.
 */

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct esp_timer *esp_timer_handle_t;

typedef void (*esp_timer_cb_t)(void *arg);

typedef enum
{
    ESP_TIMER_TASK,
    ESP_TIMER_MAX,
} esp_timer_dispatch_t;

typedef struct
{
    esp_timer_cb_t callback;
    void *arg;
    esp_timer_dispatch_t dispatch_method;
    const char *name;
    bool skip_unhandled_events;
} esp_timer_create_args_t;

/// ESP_ERR_INVALID_ARG without arguments or callback.
esp_err_t esp_timer_create(const esp_timer_create_args_t *create_args, esp_timer_handle_t *out_handle);

/// ESP_ERR_INVALID_STATE when the timer is already running.
esp_err_t esp_timer_start_once(esp_timer_handle_t timer, uint64_t timeout_us);

/// ESP_ERR_INVALID_STATE when the timer is already running; ESP_ERR_INVALID_ARG for a period of 0.
esp_err_t esp_timer_start_periodic(esp_timer_handle_t timer, uint64_t period);

/// ESP_ERR_INVALID_STATE when the timer is not running. A periodic timer takes timeout_us as its period.
esp_err_t esp_timer_restart(esp_timer_handle_t timer, uint64_t timeout_us);

/// ESP_ERR_INVALID_STATE when the timer is not running.
esp_err_t esp_timer_stop(esp_timer_handle_t timer);

/// ESP_ERR_INVALID_STATE when the timer is running.
esp_err_t esp_timer_delete(esp_timer_handle_t timer);

/// Microseconds on the fake clock.
int64_t esp_timer_get_time(void);

bool esp_timer_is_active(esp_timer_handle_t timer);

#ifdef __cplusplus
}
#endif

#endif // TESTS_HOST_SHIMS_ESP_TIMER_H_
