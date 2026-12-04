/*
 * BMP and PPM codecs written from scratch in C.
 * Other formats (PNG, JPEG, ...) are handled by the C++ layer through ffmpeg.
 */
#include "mpc.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ------------------------------------------------------------------ helpers */

static uint32_t rd_u32(const uint8_t *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }
static uint16_t rd_u16(const uint8_t *p) { return (uint16_t)(p[0] | p[1] << 8); }
static void     wr_u32(uint8_t *p, uint32_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24); }
static void     wr_u16(uint8_t *p, uint16_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }

static int has_ext(const char *path, const char *ext)
{
    size_t lp = strlen(path), le = strlen(ext), i;
    if (lp < le)
        return 0;
    for (i = 0; i < le; i++)
        if (tolower((unsigned char)path[lp - le + i]) != ext[i])
            return 0;
    return 1;
}

/* --------------------------------------------------------------------- PPM */

/* Reads one decimal header token, skipping whitespace and '#' comments.
 * Consumes exactly one whitespace character after the number. */
static int ppm_token(FILE *f, int *out)
{
    int  c;
    long v = 0;
    do {
        c = fgetc(f);
        if (c == '#')
            while (c != '\n' && c != EOF)
                c = fgetc(f);
    } while (c != EOF && isspace(c));
    if (c == EOF || !isdigit(c))
        return -1;
    while (c != EOF && isdigit(c)) {
        v = v * 10 + (c - '0');
        if (v > 1000000)
            return -1;
        c = fgetc(f);
    }
    if (c != EOF && !isspace(c))
        return -1;
    *out = (int)v;
    return 0;
}

int mpc_ppm_load(const char *path, mp_image *out)
{
    FILE  *f;
    char   magic[2];
    int    w, h, maxval, rc;
    size_t i, bytes;

    if (!path || !out)
        return MP_ERR_ARG;
    f = fopen(path, "rb");
    if (!f)
        return MP_ERR_IO;
    if (fread(magic, 1, 2, f) != 2 || magic[0] != 'P' || magic[1] != '6' ||
        ppm_token(f, &w) || ppm_token(f, &h) || ppm_token(f, &maxval) ||
        maxval < 1 || maxval > 255) {
        fclose(f);
        return MP_ERR_FORMAT;
    }
    if ((rc = mpc_image_alloc(out, w, h)) != MP_OK) {
        fclose(f);
        return rc == MP_ERR_ARG ? MP_ERR_FORMAT : rc;
    }
    bytes = mpc_image_bytes(out);
    if (fread(out->data, 1, bytes, f) != bytes) {
        fclose(f);
        mpc_image_free(out);
        return MP_ERR_FORMAT;
    }
    fclose(f);
    if (maxval != 255)
        for (i = 0; i < bytes; i++)
            out->data[i] = (uint8_t)((out->data[i] * 255 + maxval / 2) / maxval);
    return MP_OK;
}

int mpc_ppm_save(const char *path, const mp_image *img)
{
    FILE  *f;
    size_t bytes;
    int    ok;
    if (!path || !img || !img->data)
        return MP_ERR_ARG;
    f = fopen(path, "wb");
    if (!f)
        return MP_ERR_IO;
    bytes = mpc_image_bytes(img);
    ok = fprintf(f, "P6\n%d %d\n255\n", img->width, img->height) > 0 &&
         fwrite(img->data, 1, bytes, f) == bytes;
    ok = (fclose(f) == 0) && ok;
    return ok ? MP_OK : MP_ERR_IO;
}

/* --------------------------------------------------------------------- BMP */

int mpc_bmp_load(const char *path, mp_image *out)
{
    FILE     *f;
    uint8_t   hdr[54], *row = NULL;
    uint32_t  offset, compression;
    int32_t   w, h;
    uint16_t  bpp;
    int       bottom_up, y, x, rc, bpp_bytes;
    size_t    row_size;

    if (!path || !out)
        return MP_ERR_ARG;
    f = fopen(path, "rb");
    if (!f)
        return MP_ERR_IO;
    if (fread(hdr, 1, sizeof hdr, f) != sizeof hdr || hdr[0] != 'B' || hdr[1] != 'M' ||
        rd_u32(hdr + 14) < 40) {
        fclose(f);
        return MP_ERR_FORMAT;
    }
    offset      = rd_u32(hdr + 10);
    w           = (int32_t)rd_u32(hdr + 18);
    h           = (int32_t)rd_u32(hdr + 22);
    bpp         = rd_u16(hdr + 28);
    compression = rd_u32(hdr + 30);

    /* Uncompressed 24-bit, or 32-bit (plain or BGRA bitfields). */
    if (!((bpp == 24 && compression == 0) || (bpp == 32 && (compression == 0 || compression == 3))) ||
        h == INT32_MIN) {
        fclose(f);
        return MP_ERR_UNSUPPORTED;
    }
    bottom_up = h > 0;
    if (h < 0)
        h = -h;
    if ((rc = mpc_image_alloc(out, w, h)) != MP_OK) {
        fclose(f);
        return rc == MP_ERR_ARG ? MP_ERR_FORMAT : rc;
    }
    bpp_bytes = bpp / 8;
    row_size  = (((size_t)w * bpp + 31) / 32) * 4;
    row       = (uint8_t *)malloc(row_size);
    if (!row || fseek(f, (long)offset, SEEK_SET) != 0) {
        rc = row ? MP_ERR_FORMAT : MP_ERR_NOMEM;
        goto fail;
    }
    for (y = 0; y < h; y++) {
        uint8_t *dst = out->data + (size_t)(bottom_up ? h - 1 - y : y) * (size_t)w * 3;
        if (fread(row, 1, row_size, f) != row_size) {
            rc = MP_ERR_FORMAT;
            goto fail;
        }
        for (x = 0; x < w; x++) { /* BGR(A) -> RGB */
            const uint8_t *s = row + (size_t)x * bpp_bytes;
            dst[x * 3 + 0] = s[2];
            dst[x * 3 + 1] = s[1];
            dst[x * 3 + 2] = s[0];
        }
    }
    free(row);
    fclose(f);
    return MP_OK;

fail:
    free(row);
    fclose(f);
    mpc_image_free(out);
    return rc;
}

int mpc_bmp_save(const char *path, const mp_image *img)
{
    FILE    *f;
    uint8_t  hdr[54], *row;
    size_t   row_size;
    uint64_t file_size;
    int      x, y, ok = 1;

    if (!path || !img || !img->data)
        return MP_ERR_ARG;
    row_size  = ((size_t)img->width * 3 + 3) & ~(size_t)3;
    file_size = 54 + (uint64_t)row_size * (uint64_t)img->height;
    if (file_size > 0xFFFFFFFFu)
        return MP_ERR_ARG;

    memset(hdr, 0, sizeof hdr);
    hdr[0] = 'B';
    hdr[1] = 'M';
    wr_u32(hdr + 2, (uint32_t)file_size);
    wr_u32(hdr + 10, 54);
    wr_u32(hdr + 14, 40);
    wr_u32(hdr + 18, (uint32_t)img->width);
    wr_u32(hdr + 22, (uint32_t)img->height); /* positive height = bottom-up */
    wr_u16(hdr + 26, 1);
    wr_u16(hdr + 28, 24);
    wr_u32(hdr + 34, (uint32_t)(row_size * (size_t)img->height));
    wr_u32(hdr + 38, 2835); /* 72 DPI */
    wr_u32(hdr + 42, 2835);

    row = (uint8_t *)calloc(row_size, 1);
    if (!row)
        return MP_ERR_NOMEM;
    f = fopen(path, "wb");
    if (!f) {
        free(row);
        return MP_ERR_IO;
    }
    ok = fwrite(hdr, 1, sizeof hdr, f) == sizeof hdr;
    for (y = img->height - 1; ok && y >= 0; y--) {
        const uint8_t *src = img->data + (size_t)y * (size_t)img->width * 3;
        for (x = 0; x < img->width; x++) { /* RGB -> BGR */
            row[x * 3 + 0] = src[x * 3 + 2];
            row[x * 3 + 1] = src[x * 3 + 1];
            row[x * 3 + 2] = src[x * 3 + 0];
        }
        ok = fwrite(row, 1, row_size, f) == row_size;
    }
    free(row);
    ok = (fclose(f) == 0) && ok;
    return ok ? MP_OK : MP_ERR_IO;
}

/* ---------------------------------------------------------------- dispatch */

int mpc_image_load(const char *path, mp_image *out)
{
    if (!path || !out)
        return MP_ERR_ARG;
    if (has_ext(path, ".bmp"))
        return mpc_bmp_load(path, out);
    if (has_ext(path, ".ppm") || has_ext(path, ".pnm"))
        return mpc_ppm_load(path, out);
    return MP_ERR_UNSUPPORTED;
}

int mpc_image_save(const char *path, const mp_image *img)
{
    if (!path || !img)
        return MP_ERR_ARG;
    if (has_ext(path, ".bmp"))
        return mpc_bmp_save(path, img);
    if (has_ext(path, ".ppm") || has_ext(path, ".pnm"))
        return mpc_ppm_save(path, img);
    return MP_ERR_UNSUPPORTED;
}
