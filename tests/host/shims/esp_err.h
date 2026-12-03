#ifndef TESTS_HOST_SHIMS_ESP_ERR_H_
#define TESTS_HOST_SHIMS_ESP_ERR_H_

/**
 * @file
 * @brief Host shim for ESP-IDF's esp_err.h
 *
 * Same type, codes and values as ESP-IDF v5.5 (components/esp_common/include/esp_err.h), for host tests of
 * code that returns or checks esp_err_t. Only add_unit_test() targets see this folder.
 */

#ifdef __cplusplus
extern "C" {
#endif

typedef int esp_err_t;

#define ESP_OK 0
#define ESP_FAIL -1
#define ESP_ERR_NO_MEM 0x101
#define ESP_ERR_INVALID_ARG 0x102
#define ESP_ERR_INVALID_STATE 0x103
#define ESP_ERR_INVALID_SIZE 0x104
#define ESP_ERR_NOT_FOUND 0x105
#define ESP_ERR_NOT_SUPPORTED 0x106
#define ESP_ERR_TIMEOUT 0x107

static inline const char *esp_err_to_name(esp_err_t code)
{
    switch (code)
    {
        case ESP_OK:
            return "ESP_OK";
        case ESP_FAIL:
            return "ESP_FAIL";
        case ESP_ERR_NO_MEM:
            return "ESP_ERR_NO_MEM";
        case ESP_ERR_INVALID_ARG:
            return "ESP_ERR_INVALID_ARG";
        case ESP_ERR_INVALID_STATE:
            return "ESP_ERR_INVALID_STATE";
        case ESP_ERR_INVALID_SIZE:
            return "ESP_ERR_INVALID_SIZE";
        case ESP_ERR_NOT_FOUND:
            return "ESP_ERR_NOT_FOUND";
        case ESP_ERR_NOT_SUPPORTED:
            return "ESP_ERR_NOT_SUPPORTED";
        case ESP_ERR_TIMEOUT:
            return "ESP_ERR_TIMEOUT";
        default:
            return "UNKNOWN ERROR";
    }
}

#ifdef __cplusplus
}
#endif

#endif // TESTS_HOST_SHIMS_ESP_ERR_H_
