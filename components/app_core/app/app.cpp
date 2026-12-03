#include "app/app.hpp"

// TEMPLATE-EXAMPLE-BEGIN boot_counter
#include <string>
#include <utility>

// TEMPLATE-EXAMPLE-END boot_counter
#include "logger/logger.hpp"

namespace
{
static constexpr std::string_view TAG = "App";
}

// TEMPLATE-EXAMPLE-BEGIN boot_counter
App::App(std::shared_ptr<BootCounterIf> bootCounter) : m_bootCounter(std::move(bootCounter))
{
}

// TEMPLATE-EXAMPLE-END boot_counter
void App::init()
{
    logger::info(TAG, "Initialising application...");

    // TEMPLATE-EXAMPLE-BEGIN boot_counter
    // A failing boot counter must not stop the firmware: warn and carry on without a count.
    const auto bootCount = m_bootCounter->countBoot();
    if (bootCount.has_value())
    {
        logger::info(TAG, "Boot count: " + std::to_string(*bootCount));
    }
    else
    {
        logger::warn(TAG, "Boot counter unavailable, continuing without it.");
    }

    // TEMPLATE-EXAMPLE-END boot_counter
    // TODO: Call init/start on each component, e.g.:
    //   m_someComponent->init();

    logger::info(TAG, "Application initialised.");
}

void App::run()
{
    logger::info(TAG, "Application running.");

    // TODO: Block here waiting for a shutdown/reboot signal, e.g.:
    //   while (!m_systemControl->shouldReboot()) {
    //       vTaskDelay(pdMS_TO_TICKS(100));
    //   }
}
