#ifndef TESTS_HOST_UTILS_INCLUDE_LOGGER_CAPTURE_HPP_
#define TESTS_HOST_UTILS_INCLUDE_LOGGER_CAPTURE_HPP_

#include <string>
#include <string_view>
#include <vector>

// Lines the host logger (utils/src/logger_mock.cpp) has printed, for tests that check what a component logs.
// Each line is "<level> <tag>: <message>", for example "W App: Boot counter unavailable".
namespace logger_capture
{

const std::vector<std::string> &lines();

void clear();

/// @brief True when any captured line contains text.
bool contains(std::string_view text);

} // namespace logger_capture

#endif // TESTS_HOST_UTILS_INCLUDE_LOGGER_CAPTURE_HPP_
