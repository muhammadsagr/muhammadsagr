#include "pipeline.hpp"

#include <cerrno>
#include <cmath>
#include <cstdlib>
#include <sstream>

#include "error.hpp"

namespace mp {

static std::string trim(const std::string& s)
{
    const auto b = s.find_first_not_of(" \t\r\n");
    if (b == std::string::npos) return "";
    const auto e = s.find_last_not_of(" \t\r\n");
    return s.substr(b, e - b + 1);
}

static std::string formatFloat(float v)
{
    std::ostringstream os;
    os << v;
    return os.str();
}

Pipeline Pipeline::parse(const std::string& spec)
{
    Pipeline p;
    std::string token;
    std::stringstream ss(spec);
    while (std::getline(ss, token, ',')) {
        // '|' is accepted as a separator too.
        std::stringstream inner(token);
        std::string part;
        while (std::getline(inner, part, '|')) {
            part = trim(part);
            if (part.empty()) continue;

            std::string name = part, value;
            const auto sep = part.find_first_of(":=");
            if (sep != std::string::npos) {
                name = trim(part.substr(0, sep));
                value = trim(part.substr(sep + 1));
            }
            const mpc_filter* f = mpc_filter_find(name.c_str());
            if (!f) throw Error(MP_ERR_UNKNOWN_FILTER, "unknown filter '" + name + "'");

            float param = f->default_param;
            if (!value.empty()) {
                if (!f->has_param) throw Error(MP_ERR_ARG, "filter '" + name + "' takes no parameter");
                char* end = nullptr;
                errno = 0;
                param = std::strtof(value.c_str(), &end);
                if (errno || end == value.c_str() || *end != '\0' || !std::isfinite(param))
                    throw Error(MP_ERR_ARG, "bad number '" + value + "' for filter '" + name + "'");
                if (param < f->min_param || param > f->max_param)
                    throw Error(MP_ERR_ARG, "'" + name + "' expects a value between " + formatFloat(f->min_param) +
                                                " and " + formatFloat(f->max_param) + ", got " + value);
            }
            p.steps_.push_back({f, param});
        }
    }
    if (p.steps_.empty()) throw Error(MP_ERR_ARG, "the pipeline is empty");
    return p;
}

void Pipeline::apply(mp_image& image) const
{
    for (const auto& step : steps_) {
        const int rc = step.filter->apply(&image, step.param);
        if (rc != MP_OK) throw Error(rc, std::string("filter '") + step.filter->name + "' failed");
    }
}

std::string Pipeline::describe() const
{
    std::string out;
    for (const auto& s : steps_) {
        if (!out.empty()) out += " -> ";
        out += s.filter->name;
        if (s.filter->has_param) out += "(" + formatFloat(s.param) + ")";
    }
    return out;
}

} // namespace mp
