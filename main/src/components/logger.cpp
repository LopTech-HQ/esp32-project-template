#include "component_interfaces/logger.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstring>

#include <esp_log.h>

// ─── Production logger implementation ─────────────────────────────────────────
//
// Wraps ESP-IDF ESP_LOGx macros. This is the only file in the business-logic
// layer that is allowed to include <esp_log.h>.
//
// std::string_view is not guaranteed to be null-terminated, so the message is
// printed with an explicit length ("%.*s") and the tag is copied into a
// null-terminated buffer (ESP-IDF uses the tag as a C string for per-tag level
// filtering). Tags longer than MAX_TAG_LENGTH are truncated.
//
// The host-test counterpart is tests/host/utils/src/logger_mock.cpp which uses
// printf instead, keeping all other source files ESP-IDF-free.
// ──────────────────────────────────────────────────────────────────────────────

namespace
{

constexpr std::size_t MAX_TAG_LENGTH = 31;

class TagBuffer
{
public:
    explicit TagBuffer(std::string_view tag)
    {
        const std::size_t length = std::min(tag.size(), MAX_TAG_LENGTH);
        std::memcpy(m_buffer.data(), tag.data(), length);
        m_buffer[length] = '\0';
    }

    TagBuffer(const TagBuffer &) = delete;
    TagBuffer &operator=(const TagBuffer &) = delete;
    TagBuffer(TagBuffer &&) = delete;
    TagBuffer &operator=(TagBuffer &&) = delete;
    ~TagBuffer() = default;

    const char *c_str() const
    {
        return m_buffer.data();
    }

private:
    std::array<char, MAX_TAG_LENGTH + 1> m_buffer{};
};

int length(std::string_view message)
{
    return static_cast<int>(message.size());
}

} // namespace

namespace logger
{

void error(std::string_view tag, std::string_view message)
{
    const TagBuffer tagBuffer(tag);
    ESP_LOGE(tagBuffer.c_str(), "%.*s", length(message), message.data());
}

void warn(std::string_view tag, std::string_view message)
{
    const TagBuffer tagBuffer(tag);
    ESP_LOGW(tagBuffer.c_str(), "%.*s", length(message), message.data());
}

void info(std::string_view tag, std::string_view message)
{
    const TagBuffer tagBuffer(tag);
    ESP_LOGI(tagBuffer.c_str(), "%.*s", length(message), message.data());
}

void debug(std::string_view tag, std::string_view message)
{
    const TagBuffer tagBuffer(tag);
    ESP_LOGD(tagBuffer.c_str(), "%.*s", length(message), message.data());
}

void verbose(std::string_view tag, std::string_view message)
{
    const TagBuffer tagBuffer(tag);
    ESP_LOGV(tagBuffer.c_str(), "%.*s", length(message), message.data());
}

} // namespace logger
