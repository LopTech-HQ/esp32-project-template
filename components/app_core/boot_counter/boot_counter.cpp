#include "boot_counter/boot_counter.hpp"

#include <string>

#include "logger/logger.hpp"

#include "nvs.h"
#include "nvs_flash.h"

namespace
{
constexpr const char *NVS_NAMESPACE = "boot";
constexpr const char *NVS_KEY = "count";

// Initialises the default NVS partition. Erases it first when it is full or was written by a newer NVS
// version, as ESP-IDF's examples do.
esp_err_t initNvs()
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND)
    {
        err = nvs_flash_erase();
        if (err == ESP_OK)
        {
            err = nvs_flash_init();
        }
    }
    return err;
}
} // namespace

std::optional<uint32_t> BootCounter::countBoot()
{
    esp_err_t err = initNvs();
    if (err != ESP_OK)
    {
        logger::error(TAG, std::string("NVS init failed: ") + esp_err_to_name(err));
        return std::nullopt;
    }

    nvs_handle_t handle = 0;
    err = nvs_open(NVS_NAMESPACE, NVS_READWRITE, &handle);
    if (err != ESP_OK)
    {
        logger::error(TAG, std::string("Opening NVS failed: ") + esp_err_to_name(err));
        return std::nullopt;
    }

    uint32_t count = 0;
    err = nvs_get_u32(handle, NVS_KEY, &count);
    if (err != ESP_OK && err != ESP_ERR_NVS_NOT_FOUND)
    {
        nvs_close(handle);
        logger::error(TAG, std::string("Reading the boot count failed: ") + esp_err_to_name(err));
        return std::nullopt;
    }

    ++count;
    err = nvs_set_u32(handle, NVS_KEY, count);
    if (err == ESP_OK)
    {
        err = nvs_commit(handle);
    }
    nvs_close(handle);
    if (err != ESP_OK)
    {
        logger::error(TAG, std::string("Storing the boot count failed: ") + esp_err_to_name(err));
        return std::nullopt;
    }
    return count;
}
