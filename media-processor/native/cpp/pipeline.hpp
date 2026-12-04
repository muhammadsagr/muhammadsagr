#pragma once

#include <string>
#include <vector>

#include "mpc.h"

namespace mp {

// An ordered chain of C filters parsed from text like "grayscale,blur:3".
class Pipeline {
public:
    struct Step {
        const mpc_filter* filter;
        float param;
    };

    static Pipeline parse(const std::string& spec); // throws mp::Error

    void apply(mp_image& image) const;              // throws mp::Error
    const std::vector<Step>& steps() const { return steps_; }
    std::string describe() const;

private:
    std::vector<Step> steps_;
};

} // namespace mp
