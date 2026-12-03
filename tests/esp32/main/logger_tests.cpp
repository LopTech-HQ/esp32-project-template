#include <algorithm>
#include <array>
#include <cstdarg>
#include <cstdio>
#include <string>
#include <string_view>

#include <esp_log.h>

#include "logger/logger.hpp"

#include "unity.h"
#error "Deliberate test app break for the PR checks proof (#14)"

// ─── Logger on-target tests ───────────────────────────────────────────────────
//
// The production logger hands each message to ESP-IDF's log output. These tests capture that output through
// esp_log_set_vprintf() and check the exact characters printed after "<tag>: ".
// ──────────────────────────────────────────────────────────────────────────────

namespace
{

std::string captured_output;

int capture_vprintf(const char *format, va_list args)
{
    std::array<char, 256> line{};
    const int written = std::vsnprintf(line.data(), line.size(), format, args);
    if (written > 0)
    {
        captured_output.append(line.data(), std::min<std::size_t>(written, line.size() - 1));
    }
    return written;
}

// Logs one message through the production logger and returns what reached ESP-IDF's output. The original
// output function is restored before any assertion runs.
std::string capture_info(std::string_view tag, std::string_view message)
{
    captured_output.clear();
    const vprintf_like_t previous = esp_log_set_vprintf(capture_vprintf);
    logger::info(tag, message);
    esp_log_set_vprintf(previous);
    return captured_output;
}

// Drops the "I (<timestamp>) " prefix, leaving "<tag>: <message>\n".
std::string without_prefix(const std::string &line)
{
    const std::size_t end = line.find(") ");
    return end == std::string::npos ? line : line.substr(end + 2);
}

} // namespace

TEST_CASE("logger prints exactly the characters of a string_view inside a larger buffer", "[logger]")
{
    // Neither view is null-terminated: both point into the middle of the buffer.
    const char buffer[] = "<<LoggerTest>><<hello>>";
    const std::string_view tag(buffer + 2, 10);
    const std::string_view message(buffer + 16, 5);

    const std::string output = capture_info(tag, message);

    TEST_ASSERT_EQUAL_STRING("LoggerTest: hello\n", without_prefix(output).c_str());
}

TEST_CASE("logger truncates a tag longer than its maximum", "[logger]")
{
    std::string longTag;
    for (int i = 0; i < 64; ++i)
    {
        longTag.push_back(static_cast<char>('A' + (i % 26)));
    }

    const std::string line = without_prefix(capture_info(longTag, "message"));
    const std::size_t separator = line.find(": message\n");

    TEST_ASSERT_TRUE_MESSAGE(separator != std::string::npos, line.c_str());
    const std::string printedTag = line.substr(0, separator);
    TEST_ASSERT_GREATER_THAN(0, printedTag.size());
    TEST_ASSERT_LESS_THAN(longTag.size(), printedTag.size());
    TEST_ASSERT_EQUAL_STRING(longTag.substr(0, printedTag.size()).c_str(), printedTag.c_str());
}
