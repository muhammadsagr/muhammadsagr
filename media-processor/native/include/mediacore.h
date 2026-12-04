/*
 * mediacore - public C API of the media processor.
 *
 * Implemented in C++ (native/cpp/api.cpp) on top of the C filter core,
 * and consumed from C# through P/Invoke (dotnet/MediaStudio/Native.cs).
 * Every function is safe to call from several threads at once.
 *
 * Pipelines are text such as "grayscale,blur:3,contrast:1.4":
 * filters separated by ',' (or '|'), an optional parameter after ':' (or '=').
 */
#ifndef MEDIACORE_H
#define MEDIACORE_H

#include "mediacore_status.h"

#if defined(_WIN32)
#  ifdef MEDIACORE_BUILDING
#    define MP_API __declspec(dllexport)
#  else
#    define MP_API __declspec(dllimport)
#  endif
#else
#  define MP_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* Progress callback for video. Return non-zero to cancel.
 * total is 0 when the frame count is unknown. */
typedef int (*mp_progress_cb)(long long done, long long total, void *user);

MP_API const char *mp_version(void);
MP_API const char *mp_status_message(int status);

MP_API int mp_filter_count(void);
MP_API int mp_filter_get(int index, const char **name, const char **description,
                         int *has_param, float *default_param,
                         float *min_param, float *max_param);

/* Checks a pipeline without touching any file. */
MP_API int mp_validate_pipeline(const char *pipeline, char *err, int err_len);

/* Any out pointer may be NULL. */
MP_API int mp_media_info(const char *path, int *width, int *height, double *fps,
                         long long *frames, double *duration, int *has_audio,
                         char *err, int err_len);

/* BMP/PPM are handled by the C codecs; every other format goes through ffmpeg. */
MP_API int mp_process_image(const char *input, const char *output,
                            const char *pipeline, char *err, int err_len);

/* threads <= 0 means "one per CPU core". Audio is kept when the output
 * container supports it. */
MP_API int mp_process_video(const char *input, const char *output,
                            const char *pipeline, int threads,
                            mp_progress_cb progress, void *user,
                            char *err, int err_len);

#ifdef __cplusplus
}
#endif

#endif
