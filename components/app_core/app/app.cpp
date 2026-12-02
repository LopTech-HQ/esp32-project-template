#include "app/app.hpp"

#include <string>
#include <utility>

#include "logger/logger.hpp"

namespace
{
static constexpr std::string_view TAG = "App";
}

App::App(std::shared_ptr<BootCounterIf> bootCounter) : m_bootCounter(std::move(bootCounter))
{
}

void App::init()
{
    logger::info(TAG, "Initialising application...");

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
