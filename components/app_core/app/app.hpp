#ifndef COMPONENTS_APP_CORE_APP_APP_HPP_
#define COMPONENTS_APP_CORE_APP_APP_HPP_

/**
 * @file
 * @brief App
 *
 * The application orchestrator. Owns shared_ptr references to all top-level
 * business-logic components. Responsible for initialisation sequencing and
 * running the main event loop (or blocking until a shutdown signal is received).
 *
 * Dependencies are injected through the constructor — App itself does NOT
 * instantiate any concrete classes.
 *
 * TODO: Add your component shared_ptrs as constructor parameters and members.
 */

#include <memory>

// TEMPLATE-EXAMPLE-BEGIN boot_counter
#include "boot_counter/boot_counter_if.hpp"

// TEMPLATE-EXAMPLE-END boot_counter
class App
{
public:
    // TODO: Add std::shared_ptr<SomeComponentIf> parameters as needed.
    // TEMPLATE-EXAMPLE-BEGIN boot_counter
    // bootCounter is an example dependency (boot_counter/), used by the fault-injection example.
    explicit App(std::shared_ptr<BootCounterIf> bootCounter);
    // TEMPLATE-EXAMPLE-ELSE boot_counter
    // App() = default;
    // TEMPLATE-EXAMPLE-END boot_counter

    App(const App &) = delete;
    App &operator=(const App &) = delete;
    App(App &&) = delete;
    App &operator=(App &&) = delete;

    ~App() = default;

    /// @brief Initialise all components. Call once before run().
    void init();

    /// @brief Enter the main run loop. Blocks until shutdown.
    void run();

private:
    // TODO: One member per constructor parameter, e.g. std::shared_ptr<SomeComponentIf> m_someComponent;
    // TEMPLATE-EXAMPLE-BEGIN boot_counter
    std::shared_ptr<BootCounterIf> m_bootCounter;
    // TEMPLATE-EXAMPLE-END boot_counter
};

#endif // COMPONENTS_APP_CORE_APP_APP_HPP_
