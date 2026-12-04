/*
 * mpc - the C core: an RGB24 image type, pixel filters and BMP/PPM codecs.
 * Plain C99, no dependencies beyond libc and libm.
 */
#ifndef MPC_H
#define MPC_H

#include <stddef.h>
#include <stdint.h>
#include "mediacore_status.h"

#ifdef __cplusplus
extern "C" {
#endif

#define MPC_MAX_DIM 16384

/* RGB24, row-major, tightly packed (stride = width * 3). */
typedef struct {
    int      width;
    int      height;
    uint8_t *data;
} mp_image;

int    mpc_image_alloc(mp_image *img, int width, int height);
void   mpc_image_free(mp_image *img);
size_t mpc_image_bytes(const mp_image *img);

/* A filter works in place and never changes the image size,
 * so video frames keep their dimensions through any pipeline. */
typedef int (*mpc_filter_fn)(mp_image *img, float param);

typedef struct {
    const char   *name;
    const char   *description;
    int           has_param;
    float         default_param;
    float         min_param;
    float         max_param;
    mpc_filter_fn apply;
} mpc_filter;

int               mpc_filter_count(void);
const mpc_filter *mpc_filter_at(int index);
const mpc_filter *mpc_filter_find(const char *name); /* case-insensitive */

/* Codecs. mpc_image_load/save pick by extension (.bmp, .ppm, .pnm) and
 * return MP_ERR_UNSUPPORTED for anything else. */
int mpc_image_load(const char *path, mp_image *out);
int mpc_image_save(const char *path, const mp_image *img);
int mpc_ppm_load(const char *path, mp_image *out);
int mpc_ppm_save(const char *path, const mp_image *img);
int mpc_bmp_load(const char *path, mp_image *out);
int mpc_bmp_save(const char *path, const mp_image *img);

#ifdef __cplusplus
}
#endif

#endif
