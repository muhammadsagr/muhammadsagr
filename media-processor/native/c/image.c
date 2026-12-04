#include "mpc.h"

#include <stdlib.h>

int mpc_image_alloc(mp_image *img, int width, int height)
{
    uint8_t *data;
    if (!img || width <= 0 || height <= 0 || width > MPC_MAX_DIM || height > MPC_MAX_DIM)
        return MP_ERR_ARG;
    data = (uint8_t *)calloc((size_t)width * (size_t)height, 3);
    if (!data)
        return MP_ERR_NOMEM;
    img->width  = width;
    img->height = height;
    img->data   = data;
    return MP_OK;
}

void mpc_image_free(mp_image *img)
{
    if (!img)
        return;
    free(img->data);
    img->data   = NULL;
    img->width  = 0;
    img->height = 0;
}

size_t mpc_image_bytes(const mp_image *img)
{
    return img ? (size_t)img->width * (size_t)img->height * 3 : 0;
}
