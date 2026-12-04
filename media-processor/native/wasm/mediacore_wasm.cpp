// WebAssembly entry points for the browser version.
// The pixel work is the same C core (native/c); this C++ layer parses the
// pipeline text and runs the chain on an RGBA frame from a <canvas>.
// Built without exceptions or I/O so the module needs no JavaScript glue.
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "mpc.h"

#define EXPORT extern "C" __attribute__((used, visibility("default")))

namespace {

struct Step {
    const mpc_filter* filter;
    float param;
};

constexpr int kMaxSteps = 64;

bool isSpace(char c) { return c == ' ' || c == '\t' || c == '\r' || c == '\n'; }

// Parses "grayscale,blur:3|contrast=1.4". Returns the step count, or -1 with err filled.
int parsePipeline(const char* spec, Step* steps, char* err, int errLen)
{
    int count = 0;
    const char* p = spec;
    while (*p) {
        const char* start = p;
        while (*p && *p != ',' && *p != '|') ++p;
        const char* end = p;
        if (*p) ++p;
        while (start < end && isSpace(*start)) ++start;
        while (end > start && isSpace(end[-1])) --end;
        if (start == end) continue;

        const char* sep = start;
        while (sep < end && *sep != ':' && *sep != '=') ++sep;
        const char* nameEnd = sep;
        while (nameEnd > start && isSpace(nameEnd[-1])) --nameEnd;

        char name[32];
        const int nameLen = static_cast<int>(nameEnd - start);
        if (nameLen <= 0 || nameLen >= static_cast<int>(sizeof name)) {
            std::snprintf(err, errLen, "bad filter name");
            return -1;
        }
        std::memcpy(name, start, nameLen);
        name[nameLen] = '\0';
        const mpc_filter* f = mpc_filter_find(name);
        if (!f) {
            std::snprintf(err, errLen, "unknown filter '%s'", name);
            return -1;
        }

        float param = f->default_param;
        if (sep < end) {
            const char* v = sep + 1;
            while (v < end && isSpace(*v)) ++v;
            char value[32];
            const int valueLen = static_cast<int>(end - v);
            if (valueLen > 0) {
                if (!f->has_param) {
                    std::snprintf(err, errLen, "filter '%s' takes no parameter", name);
                    return -1;
                }
                if (valueLen >= static_cast<int>(sizeof value)) {
                    std::snprintf(err, errLen, "bad number for '%s'", name);
                    return -1;
                }
                std::memcpy(value, v, valueLen);
                value[valueLen] = '\0';
                char* stop = nullptr;
                param = std::strtof(value, &stop);
                if (stop == value || *stop != '\0' || !std::isfinite(param)) {
                    std::snprintf(err, errLen, "bad number '%s' for '%s'", value, name);
                    return -1;
                }
                if (param < f->min_param || param > f->max_param) {
                    std::snprintf(err, errLen, "'%s' expects %g to %g", name, f->min_param, f->max_param);
                    return -1;
                }
            }
        }
        if (count == kMaxSteps) {
            std::snprintf(err, errLen, "too many filters");
            return -1;
        }
        steps[count++] = {f, param};
    }
    if (count == 0) std::snprintf(err, errLen, "the pipeline is empty");
    return count == 0 ? -1 : count;
}

// Reused RGB scratch buffer, so a video does not allocate on every frame.
uint8_t* g_rgb = nullptr;
size_t g_rgbSize = 0;

} // namespace

EXPORT void* mpw_malloc(int bytes) { return std::malloc(static_cast<size_t>(bytes)); }
EXPORT void mpw_free(void* p) { std::free(p); }

EXPORT int mpw_filter_count() { return mpc_filter_count(); }
EXPORT const char* mpw_filter_name(int i) { return mpc_filter_at(i) ? mpc_filter_at(i)->name : ""; }
EXPORT const char* mpw_filter_description(int i) { return mpc_filter_at(i) ? mpc_filter_at(i)->description : ""; }
EXPORT int mpw_filter_has_param(int i) { return mpc_filter_at(i) ? mpc_filter_at(i)->has_param : 0; }
EXPORT float mpw_filter_default(int i) { return mpc_filter_at(i) ? mpc_filter_at(i)->default_param : 0; }
EXPORT float mpw_filter_min(int i) { return mpc_filter_at(i) ? mpc_filter_at(i)->min_param : 0; }
EXPORT float mpw_filter_max(int i) { return mpc_filter_at(i) ? mpc_filter_at(i)->max_param : 0; }

// Validates a pipeline without touching pixels. 0 = ok.
EXPORT int mpw_validate(const char* spec, char* err, int errLen)
{
    Step steps[kMaxSteps];
    return parsePipeline(spec, steps, err, errLen) < 0 ? MP_ERR_ARG : MP_OK;
}

// Runs the pipeline in place on RGBA pixels (alpha is kept). 0 = ok.
EXPORT int mpw_run_rgba(uint8_t* rgba, int width, int height, const char* spec, char* err, int errLen)
{
    Step steps[kMaxSteps];
    const int count = parsePipeline(spec, steps, err, errLen);
    if (count < 0) return MP_ERR_ARG;
    if (width <= 0 || height <= 0 || width > MPC_MAX_DIM || height > MPC_MAX_DIM) {
        std::snprintf(err, errLen, "bad image size");
        return MP_ERR_ARG;
    }
    const size_t pixels = static_cast<size_t>(width) * static_cast<size_t>(height);
    if (g_rgbSize < pixels * 3) {
        std::free(g_rgb);
        g_rgb = static_cast<uint8_t*>(std::malloc(pixels * 3));
        g_rgbSize = g_rgb ? pixels * 3 : 0;
        if (!g_rgb) {
            std::snprintf(err, errLen, "out of memory");
            return MP_ERR_NOMEM;
        }
    }
    for (size_t i = 0; i < pixels; ++i) std::memcpy(g_rgb + i * 3, rgba + i * 4, 3);

    mp_image img{width, height, g_rgb};
    for (int s = 0; s < count; ++s) {
        const int rc = steps[s].filter->apply(&img, steps[s].param);
        if (rc != MP_OK) {
            std::snprintf(err, errLen, "filter '%s' failed", steps[s].filter->name);
            return rc;
        }
    }
    for (size_t i = 0; i < pixels; ++i) std::memcpy(rgba + i * 4, g_rgb + i * 3, 3);
    return MP_OK;
}
