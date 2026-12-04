/* Tests for the C core: filters and codecs. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "mpc.h"

static int failures = 0;
#define CHECK(cond)                                                       \
    do {                                                                  \
        if (!(cond)) {                                                    \
            fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
            failures++;                                                   \
        }                                                                 \
    } while (0)

static void fill_pattern(mp_image *img)
{
    size_t i, n = mpc_image_bytes(img);
    for (i = 0; i < n; i++)
        img->data[i] = (uint8_t)((i * 37 + 11) % 256);
}

static int apply(mp_image *img, const char *name, float param)
{
    const mpc_filter *f = mpc_filter_find(name);
    return f ? f->apply(img, param) : MP_ERR_UNKNOWN_FILTER;
}

static void test_registry(void)
{
    int i;
    CHECK(mpc_filter_count() >= 15);
    CHECK(mpc_filter_find("GrayScale") != NULL);
    CHECK(mpc_filter_find("nope") == NULL);
    CHECK(mpc_filter_find("gray") == NULL); /* no prefix matches */
    for (i = 0; i < mpc_filter_count(); i++) {
        const mpc_filter *f = mpc_filter_at(i);
        CHECK(f->default_param >= f->min_param && f->default_param <= f->max_param);
    }
}

/* Every filter must run on awkward sizes (1x1, 1xN, odd) without crashing. */
static void test_all_filters_all_sizes(void)
{
    const int sizes[][2] = { {1, 1}, {1, 7}, {7, 1}, {13, 9}, {64, 48} };
    size_t s;
    int i;
    for (s = 0; s < sizeof sizes / sizeof sizes[0]; s++)
        for (i = 0; i < mpc_filter_count(); i++) {
            const mpc_filter *f = mpc_filter_at(i);
            mp_image img;
            CHECK(mpc_image_alloc(&img, sizes[s][0], sizes[s][1]) == MP_OK);
            fill_pattern(&img);
            CHECK(f->apply(&img, f->default_param) == MP_OK);
            CHECK(f->apply(&img, f->max_param) == MP_OK);
            mpc_image_free(&img);
        }
}

static void test_involutions(void)
{
    const char *names[] = { "invert", "flip_h", "flip_v" };
    size_t k;
    for (k = 0; k < 3; k++) {
        mp_image a, b;
        mpc_image_alloc(&a, 17, 11);
        mpc_image_alloc(&b, 17, 11);
        fill_pattern(&a);
        memcpy(b.data, a.data, mpc_image_bytes(&a));
        apply(&a, names[k], 0);
        CHECK(memcmp(a.data, b.data, mpc_image_bytes(&a)) != 0);
        apply(&a, names[k], 0);
        CHECK(memcmp(a.data, b.data, mpc_image_bytes(&a)) == 0);
        mpc_image_free(&a);
        mpc_image_free(&b);
    }
}

static void test_values(void)
{
    mp_image img;
    size_t i;
    mpc_image_alloc(&img, 9, 9);

    /* blur/sharpen/emboss keep a flat image flat */
    memset(img.data, 90, mpc_image_bytes(&img));
    apply(&img, "blur", 4);
    apply(&img, "sharpen", 2);
    for (i = 0; i < mpc_image_bytes(&img); i++)
        CHECK(img.data[i] == 90);

    /* grayscale gives equal channels */
    fill_pattern(&img);
    apply(&img, "grayscale", 0);
    for (i = 0; i < mpc_image_bytes(&img); i += 3)
        CHECK(img.data[i] == img.data[i + 1] && img.data[i + 1] == img.data[i + 2]);

    /* threshold gives only 0 or 255 */
    fill_pattern(&img);
    apply(&img, "threshold", 128);
    for (i = 0; i < mpc_image_bytes(&img); i++)
        CHECK(img.data[i] == 0 || img.data[i] == 255);

    /* brightness clamps */
    memset(img.data, 250, mpc_image_bytes(&img));
    apply(&img, "brightness", 100);
    CHECK(img.data[0] == 255);

    /* edges on a flat image is black */
    memset(img.data, 200, mpc_image_bytes(&img));
    apply(&img, "edges", 1);
    CHECK(img.data[40] == 0);

    /* pure red keeps its known luma */
    for (i = 0; i < mpc_image_bytes(&img); i += 3) {
        img.data[i] = 255; img.data[i + 1] = 0; img.data[i + 2] = 0;
    }
    apply(&img, "grayscale", 0);
    CHECK(img.data[0] == 76);

    mpc_image_free(&img);
}

static void test_codecs(void)
{
    const char *files[] = { "mpc_test_out.bmp", "mpc_test_out.ppm" };
    const int sizes[][2] = { {1, 1}, {3, 5}, {33, 17} }; /* odd widths exercise BMP padding */
    size_t k, s;
    for (k = 0; k < 2; k++)
        for (s = 0; s < 3; s++) {
            mp_image a, b;
            mpc_image_alloc(&a, sizes[s][0], sizes[s][1]);
            fill_pattern(&a);
            CHECK(mpc_image_save(files[k], &a) == MP_OK);
            CHECK(mpc_image_load(files[k], &b) == MP_OK);
            CHECK(a.width == b.width && a.height == b.height);
            CHECK(b.data && memcmp(a.data, b.data, mpc_image_bytes(&a)) == 0);
            mpc_image_free(&a);
            mpc_image_free(&b);
            remove(files[k]);
        }
    {
        mp_image img;
        CHECK(mpc_image_load("photo.png", &img) == MP_ERR_UNSUPPORTED);
        CHECK(mpc_image_load("does_not_exist.bmp", &img) == MP_ERR_IO);
    }
    {   /* a file with a bad header is rejected, not crashed on */
        FILE *f = fopen("mpc_bad.bmp", "wb");
        mp_image img;
        fputs("BM this is not a bitmap", f);
        fclose(f);
        CHECK(mpc_image_load("mpc_bad.bmp", &img) == MP_ERR_FORMAT);
        remove("mpc_bad.bmp");
    }
}

int main(void)
{
    test_registry();
    test_all_filters_all_sizes();
    test_involutions();
    test_values();
    test_codecs();
    if (failures) {
        fprintf(stderr, "%d check(s) failed\n", failures);
        return 1;
    }
    printf("C core: all checks passed\n");
    return 0;
}
