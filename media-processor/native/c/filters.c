/*
 * Pixel filters. Each one works in place on an RGB24 image and keeps its size.
 */
#include "mpc.h"

#include <ctype.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define PIXELS(img) ((size_t)(img)->width * (size_t)(img)->height)

static uint8_t clamp_u8(float v)
{
    if (v <= 0.0f)   return 0;
    if (v >= 255.0f) return 255;
    return (uint8_t)(v + 0.5f);
}

static int clamp_int(int v, int lo, int hi)
{
    return v < lo ? lo : (v > hi ? hi : v);
}

static float luma(const uint8_t *p)
{
    return 0.299f * p[0] + 0.587f * p[1] + 0.114f * p[2];
}

/* Applies a per-channel lookup table: the fastest path for point operations. */
static void apply_lut(mp_image *img, const uint8_t lut[256])
{
    size_t   n = PIXELS(img) * 3;
    uint8_t *d = img->data;
    size_t   i;
    for (i = 0; i < n; i++)
        d[i] = lut[d[i]];
}

/* ---------------------------------------------------------------- point ops */

static int f_grayscale(mp_image *img, float p)
{
    size_t   i, n = PIXELS(img);
    uint8_t *d = img->data;
    (void)p;
    for (i = 0; i < n; i++, d += 3) {
        uint8_t y = clamp_u8(luma(d));
        d[0] = d[1] = d[2] = y;
    }
    return MP_OK;
}

static int f_invert(mp_image *img, float p)
{
    uint8_t lut[256];
    int     v;
    (void)p;
    for (v = 0; v < 256; v++)
        lut[v] = (uint8_t)(255 - v);
    apply_lut(img, lut);
    return MP_OK;
}

static int f_brightness(mp_image *img, float p)
{
    uint8_t lut[256];
    int     v;
    for (v = 0; v < 256; v++)
        lut[v] = clamp_u8((float)v + p);
    apply_lut(img, lut);
    return MP_OK;
}

static int f_contrast(mp_image *img, float p)
{
    uint8_t lut[256];
    int     v;
    for (v = 0; v < 256; v++)
        lut[v] = clamp_u8(((float)v - 128.0f) * p + 128.0f);
    apply_lut(img, lut);
    return MP_OK;
}

static int f_gamma(mp_image *img, float p)
{
    uint8_t lut[256];
    int     v;
    for (v = 0; v < 256; v++)
        lut[v] = clamp_u8(255.0f * powf((float)v / 255.0f, 1.0f / p));
    apply_lut(img, lut);
    return MP_OK;
}

static int f_posterize(mp_image *img, float p)
{
    uint8_t lut[256];
    int     v, levels = clamp_int((int)lroundf(p), 2, 64);
    float   step = 255.0f / (float)(levels - 1);
    for (v = 0; v < 256; v++)
        lut[v] = clamp_u8(roundf((float)v / step) * step);
    apply_lut(img, lut);
    return MP_OK;
}

static int f_sepia(mp_image *img, float p)
{
    size_t   i, n = PIXELS(img);
    uint8_t *d = img->data;
    for (i = 0; i < n; i++, d += 3) {
        float r = d[0], g = d[1], b = d[2];
        float sr = 0.393f * r + 0.769f * g + 0.189f * b;
        float sg = 0.349f * r + 0.686f * g + 0.168f * b;
        float sb = 0.272f * r + 0.534f * g + 0.131f * b;
        d[0] = clamp_u8(r + (sr - r) * p);
        d[1] = clamp_u8(g + (sg - g) * p);
        d[2] = clamp_u8(b + (sb - b) * p);
    }
    return MP_OK;
}

static int f_saturation(mp_image *img, float p)
{
    size_t   i, n = PIXELS(img);
    uint8_t *d = img->data;
    for (i = 0; i < n; i++, d += 3) {
        float y = luma(d);
        d[0] = clamp_u8(y + ((float)d[0] - y) * p);
        d[1] = clamp_u8(y + ((float)d[1] - y) * p);
        d[2] = clamp_u8(y + ((float)d[2] - y) * p);
    }
    return MP_OK;
}

static int f_threshold(mp_image *img, float p)
{
    size_t   i, n = PIXELS(img);
    uint8_t *d = img->data;
    for (i = 0; i < n; i++, d += 3) {
        uint8_t v = luma(d) >= p ? 255 : 0;
        d[0] = d[1] = d[2] = v;
    }
    return MP_OK;
}

static int f_vignette(mp_image *img, float p)
{
    int      x, y, w = img->width, h = img->height;
    float    cx = (float)(w - 1) * 0.5f, cy = (float)(h - 1) * 0.5f;
    float    max_d2 = cx * cx + cy * cy;
    uint8_t *d = img->data;
    if (max_d2 <= 0.0f)
        return MP_OK;
    for (y = 0; y < h; y++) {
        float dy2 = ((float)y - cy) * ((float)y - cy);
        for (x = 0; x < w; x++, d += 3) {
            float dx = (float)x - cx;
            float f  = 1.0f - p * (dx * dx + dy2) / max_d2;
            if (f < 0.0f)
                f = 0.0f;
            d[0] = clamp_u8(d[0] * f);
            d[1] = clamp_u8(d[1] * f);
            d[2] = clamp_u8(d[2] * f);
        }
    }
    return MP_OK;
}

/* ---------------------------------------------------------- geometric ops */

static int f_flip_h(mp_image *img, float p)
{
    int    x, y, w = img->width;
    size_t stride = (size_t)w * 3;
    (void)p;
    for (y = 0; y < img->height; y++) {
        uint8_t *row = img->data + (size_t)y * stride;
        for (x = 0; x < w / 2; x++) {
            uint8_t *a = row + (size_t)x * 3, *b = row + (size_t)(w - 1 - x) * 3, t;
            t = a[0]; a[0] = b[0]; b[0] = t;
            t = a[1]; a[1] = b[1]; b[1] = t;
            t = a[2]; a[2] = b[2]; b[2] = t;
        }
    }
    return MP_OK;
}

static int f_flip_v(mp_image *img, float p)
{
    int      y, h = img->height;
    size_t   stride = (size_t)img->width * 3;
    uint8_t *tmp = (uint8_t *)malloc(stride);
    (void)p;
    if (!tmp)
        return MP_ERR_NOMEM;
    for (y = 0; y < h / 2; y++) {
        uint8_t *a = img->data + (size_t)y * stride;
        uint8_t *b = img->data + (size_t)(h - 1 - y) * stride;
        memcpy(tmp, a, stride);
        memcpy(a, b, stride);
        memcpy(b, tmp, stride);
    }
    free(tmp);
    return MP_OK;
}

static int f_pixelate(mp_image *img, float p)
{
    int    bx, by, x, y, w = img->width, h = img->height;
    int    block = clamp_int((int)lroundf(p), 1, 512);
    size_t stride = (size_t)w * 3;
    for (by = 0; by < h; by += block) {
        int y1 = by + block < h ? by + block : h;
        for (bx = 0; bx < w; bx += block) {
            int           x1 = bx + block < w ? bx + block : w;
            unsigned long sum[3] = {0, 0, 0}, count = (unsigned long)(x1 - bx) * (unsigned long)(y1 - by);
            uint8_t       avg[3];
            for (y = by; y < y1; y++)
                for (x = bx; x < x1; x++) {
                    const uint8_t *s = img->data + (size_t)y * stride + (size_t)x * 3;
                    sum[0] += s[0]; sum[1] += s[1]; sum[2] += s[2];
                }
            avg[0] = (uint8_t)(sum[0] / count);
            avg[1] = (uint8_t)(sum[1] / count);
            avg[2] = (uint8_t)(sum[2] / count);
            for (y = by; y < y1; y++)
                for (x = bx; x < x1; x++)
                    memcpy(img->data + (size_t)y * stride + (size_t)x * 3, avg, 3);
        }
    }
    return MP_OK;
}

/* ------------------------------------------------------------ neighbourhood */

/* One pass of a box blur over a line of `len` pixels that are `step` bytes
 * apart, using a running sum so the cost does not depend on the radius.
 * Pixels outside the line repeat the edge pixel. */
static void blur_line(const uint8_t *src, uint8_t *dst, int len, size_t step, int r)
{
    float inv = 1.0f / (float)(2 * r + 1);
    int   c, i, k;
    for (c = 0; c < 3; c++) {
        int sum = 0;
        for (k = -r; k <= r; k++)
            sum += src[(size_t)clamp_int(k, 0, len - 1) * step + c];
        for (i = 0; i < len; i++) {
            int add = clamp_int(i + r + 1, 0, len - 1);
            int rem = clamp_int(i - r, 0, len - 1);
            dst[(size_t)i * step + c] = (uint8_t)((float)sum * inv + 0.5f);
            sum += src[(size_t)add * step + c] - src[(size_t)rem * step + c];
        }
    }
}

static int f_blur(mp_image *img, float p)
{
    int      x, y, w = img->width, h = img->height, r = (int)lroundf(p);
    size_t   stride = (size_t)w * 3;
    uint8_t *tmp;
    if (r < 1)
        return MP_OK;
    tmp = (uint8_t *)malloc(mpc_image_bytes(img));
    if (!tmp)
        return MP_ERR_NOMEM;
    for (y = 0; y < h; y++)                       /* horizontal: img -> tmp */
        blur_line(img->data + (size_t)y * stride, tmp + (size_t)y * stride, w, 3, r);
    for (x = 0; x < w; x++)                       /* vertical:   tmp -> img */
        blur_line(tmp + (size_t)x * 3, img->data + (size_t)x * 3, h, stride, r);
    free(tmp);
    return MP_OK;
}

static int convolve3x3(mp_image *img, const float k[9], float bias)
{
    int      x, y, c, kx, ky, w = img->width, h = img->height;
    size_t   stride = (size_t)w * 3, bytes = mpc_image_bytes(img);
    uint8_t *src = (uint8_t *)malloc(bytes);
    if (!src)
        return MP_ERR_NOMEM;
    memcpy(src, img->data, bytes);
    for (y = 0; y < h; y++) {
        for (x = 0; x < w; x++) {
            uint8_t *out = img->data + (size_t)y * stride + (size_t)x * 3;
            for (c = 0; c < 3; c++) {
                float acc = bias;
                for (ky = -1; ky <= 1; ky++) {
                    const uint8_t *row = src + (size_t)clamp_int(y + ky, 0, h - 1) * stride;
                    for (kx = -1; kx <= 1; kx++)
                        acc += k[(ky + 1) * 3 + (kx + 1)] * row[(size_t)clamp_int(x + kx, 0, w - 1) * 3 + c];
                }
                out[c] = clamp_u8(acc);
            }
        }
    }
    free(src);
    return MP_OK;
}

static int f_sharpen(mp_image *img, float p)
{
    const float k[9] = { 0, -p, 0,  -p, 1 + 4 * p, -p,  0, -p, 0 };
    return convolve3x3(img, k, 0.0f);
}

static int f_emboss(mp_image *img, float p)
{
    const float k[9] = { -2 * p, -p, 0,  -p, 1, p,  0, p, 2 * p };
    return convolve3x3(img, k, 0.0f);
}

/* Sobel edge magnitude on the luma channel, scaled by p. */
static int f_edges(mp_image *img, float p)
{
    int    x, y, w = img->width, h = img->height;
    size_t i, n = PIXELS(img);
    float *l = (float *)malloc(n * sizeof(float));
    if (!l)
        return MP_ERR_NOMEM;
    for (i = 0; i < n; i++)
        l[i] = luma(img->data + i * 3);
    for (y = 0; y < h; y++) {
        int ym = clamp_int(y - 1, 0, h - 1), yp = clamp_int(y + 1, 0, h - 1);
        for (x = 0; x < w; x++) {
            int   xm = clamp_int(x - 1, 0, w - 1), xp = clamp_int(x + 1, 0, w - 1);
#define L(xx, yy) l[(size_t)(yy) * w + (xx)]
            float gx = -L(xm, ym) - 2 * L(xm, y) - L(xm, yp) + L(xp, ym) + 2 * L(xp, y) + L(xp, yp);
            float gy = -L(xm, ym) - 2 * L(x, ym) - L(xp, ym) + L(xm, yp) + 2 * L(x, yp) + L(xp, yp);
#undef L
            uint8_t  v = clamp_u8(sqrtf(gx * gx + gy * gy) * p);
            uint8_t *o = img->data + ((size_t)y * w + x) * 3;
            o[0] = o[1] = o[2] = v;
        }
    }
    free(l);
    return MP_OK;
}

/* ---------------------------------------------------------------- registry */

static const mpc_filter k_filters[] = {
    /* name          description                                      param? default   min      max     */
    { "grayscale",  "Convert to shades of gray",                        0,   0.0f,    0.0f,    0.0f,   f_grayscale  },
    { "invert",     "Photographic negative",                            0,   0.0f,    0.0f,    0.0f,   f_invert     },
    { "sepia",      "Warm vintage tone (param: intensity)",             1,   1.0f,    0.0f,    1.0f,   f_sepia      },
    { "brightness", "Add to every channel (param: amount)",             1,  30.0f, -255.0f,  255.0f,   f_brightness },
    { "contrast",   "Stretch around mid-gray (param: factor)",          1,   1.3f,    0.0f,    4.0f,   f_contrast   },
    { "saturation", "Color intensity, 0 = gray (param: factor)",        1,   1.5f,    0.0f,    4.0f,   f_saturation },
    { "gamma",      "Gamma correction (param: gamma)",                  1,   1.8f,    0.1f,    5.0f,   f_gamma      },
    { "threshold",  "Black and white at a luma cut-off (param: level)", 1, 128.0f,    0.0f,  255.0f,   f_threshold  },
    { "posterize",  "Reduce color levels (param: levels)",              1,   4.0f,    2.0f,   64.0f,   f_posterize  },
    { "blur",       "Box blur (param: radius in pixels)",               1,   2.0f,    0.0f,   50.0f,   f_blur       },
    { "sharpen",    "Sharpen details (param: amount)",                  1,   1.0f,    0.0f,    5.0f,   f_sharpen    },
    { "edges",      "Sobel edge detection (param: gain)",               1,   1.0f,    0.1f,   10.0f,   f_edges      },
    { "emboss",     "Relief effect (param: strength)",                  1,   1.0f,    0.0f,    5.0f,   f_emboss     },
    { "pixelate",   "Mosaic blocks (param: block size)",                1,   8.0f,    1.0f,  512.0f,   f_pixelate   },
    { "vignette",   "Darken the corners (param: strength)",             1,   0.6f,    0.0f,    1.0f,   f_vignette   },
    { "flip_h",     "Mirror left-right",                                0,   0.0f,    0.0f,    0.0f,   f_flip_h     },
    { "flip_v",     "Mirror top-bottom",                                0,   0.0f,    0.0f,    0.0f,   f_flip_v     },
};

#define FILTER_COUNT ((int)(sizeof(k_filters) / sizeof(k_filters[0])))

int mpc_filter_count(void)
{
    return FILTER_COUNT;
}

const mpc_filter *mpc_filter_at(int index)
{
    return (index >= 0 && index < FILTER_COUNT) ? &k_filters[index] : NULL;
}

const mpc_filter *mpc_filter_find(const char *name)
{
    int i;
    if (!name)
        return NULL;
    for (i = 0; i < FILTER_COUNT; i++) {
        const char *a = k_filters[i].name, *b = name;
        while (*a && *b && tolower((unsigned char)*a) == tolower((unsigned char)*b)) {
            a++;
            b++;
        }
        if (*a == '\0' && *b == '\0')
            return &k_filters[i];
    }
    return NULL;
}
