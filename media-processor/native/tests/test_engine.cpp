// Tests for the C++ engine: pipeline parsing, images through ffmpeg, video.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>

#include "media.hpp"
#include "pipeline.hpp"

static int failures = 0;
#define CHECK(cond)                                                                      \
    do {                                                                                 \
        if (!(cond)) {                                                                   \
            std::cerr << "FAIL " << __FILE__ << ":" << __LINE__ << ": " #cond "\n";      \
            ++failures;                                                                  \
        }                                                                                \
    } while (0)

template <typename F>
static int errorCode(F&& f)
{
    try {
        f();
    } catch (const mp::Error& e) {
        return e.code();
    }
    return MP_OK;
}

static void testPipelineParsing()
{
    const auto p = mp::Pipeline::parse(" grayscale , blur:3 | contrast=1.5 ");
    CHECK(p.steps().size() == 3);
    CHECK(std::string(p.steps()[1].filter->name) == "blur");
    CHECK(p.steps()[1].param == 3.0f);
    CHECK(p.steps()[2].param == 1.5f);
    CHECK(p.steps()[0].filter == mpc_filter_find("grayscale"));
    CHECK(mp::Pipeline::parse("SEPIA").steps()[0].param == 1.0f); // default param

    CHECK(errorCode([] { mp::Pipeline::parse("nope"); }) == MP_ERR_UNKNOWN_FILTER);
    CHECK(errorCode([] { mp::Pipeline::parse(""); }) == MP_ERR_ARG);
    CHECK(errorCode([] { mp::Pipeline::parse("blur:abc"); }) == MP_ERR_ARG);
    CHECK(errorCode([] { mp::Pipeline::parse("blur:3x"); }) == MP_ERR_ARG);
    CHECK(errorCode([] { mp::Pipeline::parse("blur:999"); }) == MP_ERR_ARG);
    CHECK(errorCode([] { mp::Pipeline::parse("invert:2"); }) == MP_ERR_ARG);
}

static bool haveFfmpeg()
{
    return std::system("ffmpeg -version > /dev/null 2>&1") == 0 &&
           std::system("ffprobe -version > /dev/null 2>&1") == 0;
}

static void testImagesAndVideo()
{
    // 1. BMP in the C codec -> PNG through ffmpeg -> back: lossless round trip.
    mp::Image src(31, 21);
    for (std::size_t i = 0; i < src.bytes(); ++i) src.data()[i] = static_cast<std::uint8_t>(i * 7);
    mp::saveImage("engine_src.bmp", src);
    mp::processImage("engine_src.bmp", "engine out.png", mp::Pipeline::parse("invert"));
    mp::processImage("engine out.png", "engine_back.ppm", mp::Pipeline::parse("invert"));
    const mp::Image back = mp::loadImage("engine_back.ppm");
    CHECK(back.width() == 31 && back.height() == 21);
    CHECK(std::memcmp(back.data(), src.data(), src.bytes()) == 0);

    const mp::MediaInfo pngInfo = mp::probe("engine out.png");
    CHECK(pngInfo.width == 31 && pngInfo.height == 21 && !pngInfo.hasAudio);

    // 2. A short clip with audio, run through the threaded video path.
    CHECK(std::system("ffmpeg -v error -y -f lavfi -i testsrc2=size=96x64:rate=24 "
                      "-f lavfi -i sine=frequency=440 -t 1 -c:v libx264 -pix_fmt yuv420p "
                      "-c:a aac engine_clip.mp4") == 0);
    long long lastDone = 0, calls = 0;
    mp::VideoOptions opts;
    opts.threads = 3;
    opts.progress = [&](long long done, long long) { lastDone = done; ++calls; return true; };
    mp::processVideo("engine_clip.mp4", "engine_clip_out.mp4", mp::Pipeline::parse("sepia,vignette"), opts);
    CHECK(lastDone == 24);
    CHECK(calls == 8); // 24 frames in batches of 3
    const mp::MediaInfo out = mp::probe("engine_clip_out.mp4");
    CHECK(out.width == 96 && out.height == 64);
    CHECK(out.hasAudio);
    CHECK(out.frames == 24);

    // 3. Cancelling from the progress callback.
    mp::VideoOptions cancel;
    cancel.threads = 2;
    cancel.progress = [](long long done, long long) { return done < 4; };
    CHECK(errorCode([&] { mp::processVideo("engine_clip.mp4", "engine_cancel.mp4", mp::Pipeline::parse("invert"), cancel); }) ==
          MP_ERR_CANCELLED);

    // 4. Missing input.
    CHECK(errorCode([] { mp::probe("no_such_file.mp4"); }) == MP_ERR_PROCESS);

    for (const char* f : {"engine_src.bmp", "engine out.png", "engine_back.ppm", "engine_clip.mp4",
                          "engine_clip_out.mp4", "engine_cancel.mp4"})
        std::remove(f);
}

int main()
{
    testPipelineParsing();
    if (haveFfmpeg())
        testImagesAndVideo();
    else
        std::cout << "ffmpeg not found: skipping image/video tests\n";

    if (failures) {
        std::cerr << failures << " check(s) failed\n";
        return 1;
    }
    std::cout << "C++ engine: all checks passed\n";
    return 0;
}
