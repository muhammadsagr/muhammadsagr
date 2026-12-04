#pragma once

#include <stdexcept>
#include <string>

#include "mediacore_status.h"

namespace mp {

// Exception carrying one of the MP_* status codes, so the C API can
// return the code and the message to its caller.
class Error : public std::runtime_error {
public:
    Error(int code, const std::string& message) : std::runtime_error(message), code_(code) {}
    int code() const noexcept { return code_; }

private:
    int code_;
};

} // namespace mp
