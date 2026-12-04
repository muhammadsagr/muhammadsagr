// The exported C API: thin wrappers that turn C++ exceptions into status codes.
#include "mediacore.h"

#include <cstdio>
#include <new>

#include "media.hpp"
#include "pipeline.hpp"

#ifndef MEDIACORE_VERSION
#define MEDIACORE_VERSION "1.0.0"
#endif

namespace {

void writeError(char* err, int len, const char* message)
{
    if (err && len > 0) std::snprintf(err, static_cast<std::size_t>(len), "%s", message);
}

template <typename F>
int guarded(char* err, int len, F&& body)
{
    writeError(err, len, "");
    try {
        body();
        return MP_OK;
    } catch (const mp::Error& e) {
        writeError(err, len, e.what());
        return e.code();
    } catch (const std::bad_alloc&) {
        writeError(err, len, "out of memory");
        return MP_ERR_NOMEM;
    } catch (const std::exception& e) {
        writeError(err, len, e.what());
        return MP_ERR_INTERNAL;
    } catch (...) {
        writeError(err, len, "unknown error");
        return MP_ERR_INTERNAL;
    }
}

bool missing(const char* s) { return !s || !*s; }

} // namespace

extern "C" {

MP_API const char* mp_version(void) { return MEDIACORE_VERSION; }

MP_API const char* mp_status_message(int status)
{
    switch (status) {
    case MP_OK: return "ok";
    case MP_ERR_ARG: return "invalid argument";
    case MP_ERR_NOMEM: return "out of memory";
    case MP_ERR_IO: return "file input/output error";
    case MP_ERR_FORMAT: return "bad or corrupt file format";
    case MP_ERR_UNSUPPORTED: return "unsupported format";
    case MP_ERR_UNKNOWN_FILTER: return "unknown filter";
    case MP_ERR_PROCESS: return "ffmpeg error";
    case MP_ERR_CANCELLED: return "cancelled";
    default: return "internal error";
    }
}

MP_API int mp_filter_count(void) { return mpc_filter_count(); }

MP_API int mp_filter_get(int index, const char** name, const char** description, int* has_param,
                         float* default_param, float* min_param, float* max_param)
{
    const mpc_filter* f = mpc_filter_at(index);
    if (!f) return MP_ERR_ARG;
    if (name) *name = f->name;
    if (description) *description = f->description;
    if (has_param) *has_param = f->has_param;
    if (default_param) *default_param = f->default_param;
    if (min_param) *min_param = f->min_param;
    if (max_param) *max_param = f->max_param;
    return MP_OK;
}

MP_API int mp_validate_pipeline(const char* pipeline, char* err, int err_len)
{
    return guarded(err, err_len, [&] {
        if (!pipeline) throw mp::Error(MP_ERR_ARG, "pipeline is null");
        mp::Pipeline::parse(pipeline);
    });
}

MP_API int mp_media_info(const char* path, int* width, int* height, double* fps, long long* frames,
                         double* duration, int* has_audio, char* err, int err_len)
{
    return guarded(err, err_len, [&] {
        if (missing(path)) throw mp::Error(MP_ERR_ARG, "path is empty");
        const mp::MediaInfo info = mp::probe(path);
        if (width) *width = info.width;
        if (height) *height = info.height;
        if (fps) *fps = info.fps;
        if (frames) *frames = info.frames;
        if (duration) *duration = info.duration;
        if (has_audio) *has_audio = info.hasAudio ? 1 : 0;
    });
}

MP_API int mp_process_image(const char* input, const char* output, const char* pipeline, char* err, int err_len)
{
    return guarded(err, err_len, [&] {
        if (missing(input) || missing(output) || !pipeline) throw mp::Error(MP_ERR_ARG, "input, output and pipeline are required");
        mp::processImage(input, output, mp::Pipeline::parse(pipeline));
    });
}

MP_API int mp_process_video(const char* input, const char* output, const char* pipeline, int threads,
                            mp_progress_cb progress, void* user, char* err, int err_len)
{
    return guarded(err, err_len, [&] {
        if (missing(input) || missing(output) || !pipeline) throw mp::Error(MP_ERR_ARG, "input, output and pipeline are required");
        mp::VideoOptions options;
        options.threads = threads;
        if (progress)
            options.progress = [=](long long done, long long total) { return progress(done, total, user) == 0; };
        mp::processVideo(input, output, mp::Pipeline::parse(pipeline), options);
    });
}

} // extern "C"
