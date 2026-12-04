#pragma once

#include <functional>
#include <string>

#include "image.hpp"
#include "pipeline.hpp"

namespace mp {

struct MediaInfo {
    int width = 0;
    int height = 0;
    double fps = 0.0;
    std::string fpsRational = "25"; // exact rate for the encoder, e.g. "30000/1001"
    long long frames = 0;           // 0 when unknown
    double duration = 0.0;
    bool hasAudio = false;
    std::string codec;
};

// ffprobe wrapper. Works for videos and for still images.
MediaInfo probe(const std::string& path);

// Images: BMP/PPM through the C codecs, everything else through ffmpeg.
Image loadImage(const std::string& path);
void saveImage(const std::string& path, const Image& image);
void processImage(const std::string& input, const std::string& output, const Pipeline& pipeline);

struct VideoOptions {
    int threads = 0; // <= 0: one per CPU core
    // Called after each batch of frames; return false to cancel.
    std::function<bool(long long done, long long total)> progress;
};

// Decodes with ffmpeg, runs the pipeline on several frames at once
// (one thread per frame in a batch), then re-encodes, keeping the audio.
void processVideo(const std::string& input, const std::string& output, const Pipeline& pipeline,
                  const VideoOptions& options = {});

} // namespace mp
