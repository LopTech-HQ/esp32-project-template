#include <cstdio>
#include <string>
#include <vector>

#include "logger/logger.hpp"

#include "logger_capture.hpp"

// ─── Host-test logger implementation ──────────────────────────────────────────
//
// Platform replacement for the production logger (components/app_core/logger/logger.cpp).
// Uses printf instead of ESP_LOGx macros so host unit tests compile without
// the ESP-IDF toolchain. It also records each line for logger_capture.hpp.
//
// This file is linked into every host test executable via CMakeLists.txt.
// ──────────────────────────────────────────────────────────────────────────────

namespace
{
std::vector<std::string> g_lines;

void print(char level, std::string_view tag, std::string_view message)
{
    std::printf("[%c][%.*s] %.*s\n", level, (int) tag.size(), tag.data(), (int) message.size(),
                message.data());
    g_lines.push_back(std::string(1, level) + " " + std::string(tag) + ": " + std::string(message));
}
} // namespace

namespace logger_capture
{

const std::vector<std::string> &lines()
{
    return g_lines;
}

void clear()
{
    g_lines.clear();
}

bool contains(std::string_view text)
{
    for (const auto &line : g_lines)
    {
        if (line.find(text) != std::string::npos)
        {
            return true;
        }
    }
    return false;
}

} // namespace logger_capture

namespace logger
{

void error(std::string_view tag, std::string_view message)
{
    print('E', tag, message);
}

void warn(std::string_view tag, std::string_view message)
{
    print('W', tag, message);
}

void info(std::string_view tag, std::string_view message)
{
    print('I', tag, message);
}

void debug(std::string_view tag, std::string_view message)
{
    print('D', tag, message);
}

void verbose(std::string_view tag, std::string_view message)
{
    print('V', tag, message);
}

} // namespace logger
