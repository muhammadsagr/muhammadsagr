#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <utility>

#include "error.hpp"
#include "mpc.h"

namespace mp {

// RAII owner of a C mp_image: the C++ side never leaks the C allocation.
class Image {
public:
    Image() = default;
    Image(int width, int height)
    {
        const int rc = mpc_image_alloc(&img_, width, height);
        if (rc != MP_OK) throw Error(rc, "cannot allocate a " + std::to_string(width) + "x" + std::to_string(height) + " image");
    }
    ~Image() { mpc_image_free(&img_); }

    Image(Image&& other) noexcept : img_(other.img_) { other.img_ = mp_image{}; }
    Image& operator=(Image&& other) noexcept
    {
        std::swap(img_, other.img_);
        return *this;
    }
    Image(const Image&) = delete;
    Image& operator=(const Image&) = delete;

    int width() const { return img_.width; }
    int height() const { return img_.height; }
    std::uint8_t* data() { return img_.data; }
    const std::uint8_t* data() const { return img_.data; }
    std::size_t bytes() const { return mpc_image_bytes(&img_); }
    mp_image& raw() { return img_; }
    const mp_image& raw() const { return img_; }

private:
    mp_image img_{};
};

} // namespace mp
