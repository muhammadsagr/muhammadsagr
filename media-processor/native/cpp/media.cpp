#include "media.hpp"

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <exception>
#include <map>
#include <sstream>
#include <thread>
#include <vector>

#include "subprocess.hpp"

namespace mp {

namespace {

std::string lowerExtension(const std::string& path)
{
    const auto slash = path.find_last_of("/\\");
    const auto dot = path.find_last_of('.');
    if (dot == std::string::npos || (slash != std::string::npos && dot < slash)) return "";
    std::string ext = path.substr(dot + 1);
    std::transform(ext.begin(), ext.end(), ext.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return ext;
}

// ffmpeg would read a name starting with '-' as an option.
std::string safePath(const std::string& path)
{
    return (!path.empty() && path[0] == '-') ? "./" + path : path;
}

double parseRate(const std::string& text)
{
    const auto slash = text.find('/');
    const double num = std::atof(text.substr(0, slash).c_str());
    const double den = slash == std::string::npos ? 1.0 : std::atof(text.substr(slash + 1).c_str());
    return den > 0 ? num / den : 0.0;
}

void checkDimensions(int w, int h, const std::string& path)
{
    if (w <= 0 || h <= 0 || w > MPC_MAX_DIM || h > MPC_MAX_DIM)
        throw Error(MP_ERR_FORMAT, "'" + path + "' has unsupported dimensions " + std::to_string(w) + "x" + std::to_string(h));
}

Image loadViaFfmpeg(const std::string& path)
{
    const MediaInfo info = probe(path);
    Image image(info.width, info.height);
    Subprocess dec({"ffmpeg", "-v", "error", "-nostdin", "-i", safePath(path), "-frames:v", "1",
                    "-f", "rawvideo", "-pix_fmt", "rgb24", "-"},
                   Subprocess::Direction::ReadFromChild);
    const bool ok = dec.readExact(image.data(), image.bytes());
    if (dec.finish() != 0 || !ok) throw Error(MP_ERR_PROCESS, "ffmpeg could not decode '" + path + "'");
    return image;
}

void saveViaFfmpeg(const std::string& path, const Image& image)
{
    std::vector<std::string> args = {"ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                                     "-s", std::to_string(image.width()) + "x" + std::to_string(image.height()),
                                     "-i", "-", "-frames:v", "1", "-update", "1"};
    const std::string ext = lowerExtension(path);
    if (ext == "jpg" || ext == "jpeg") args.insert(args.end(), {"-q:v", "2"});
    args.push_back(safePath(path));

    Subprocess enc(args, Subprocess::Direction::WriteToChild);
    const bool ok = enc.writeAll(image.data(), image.bytes());
    if (enc.finish() != 0 || !ok) throw Error(MP_ERR_PROCESS, "ffmpeg could not write '" + path + "'");
}

std::vector<std::string> encoderArgs(const MediaInfo& info, const std::string& input, const std::string& output)
{
    std::vector<std::string> a = {"ffmpeg", "-v", "error", "-y",
                                  "-f", "rawvideo", "-pix_fmt", "rgb24",
                                  "-s", std::to_string(info.width) + "x" + std::to_string(info.height),
                                  "-r", info.fpsRational, "-i", "-"};
    const std::string ext = lowerExtension(output);
    const bool h264 = ext == "mp4" || ext == "mov" || ext == "mkv" || ext == "m4v";
    const bool keepsAudio = h264 || ext == "webm" || ext == "avi";

    if (keepsAudio && info.hasAudio)
        a.insert(a.end(), {"-i", safePath(input), "-map", "0:v:0", "-map", "1:a:0?", "-shortest"});
    if (h264) {
        // yuv420p needs even dimensions; crop the odd pixel if there is one.
        a.insert(a.end(), {"-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "veryfast",
                           "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart"});
        if (info.hasAudio) a.insert(a.end(), {"-c:a", "aac", "-b:a", "160k"});
    }
    a.push_back(safePath(output));
    return a;
}

} // namespace

MediaInfo probe(const std::string& path)
{
    Subprocess proc({"ffprobe", "-v", "error",
                     "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,nb_frames:format=duration",
                     "-of", "compact=p=0", safePath(path)},
                    Subprocess::Direction::ReadFromChild);
    const std::string out = proc.readAll();
    if (proc.finish() != 0) throw Error(MP_ERR_PROCESS, "ffprobe could not read '" + path + "'");

    MediaInfo info;
    bool haveVideo = false;
    std::istringstream lines(out);
    std::string line;
    while (std::getline(lines, line)) {
        // Each line is one section: "codec_name=h264|codec_type=video|width=640|..."
        std::map<std::string, std::string> kv;
        std::istringstream fields(line);
        std::string field;
        while (std::getline(fields, field, '|')) {
            const auto eq = field.find('=');
            if (eq != std::string::npos) kv[field.substr(0, eq)] = field.substr(eq + 1);
        }
        const std::string type = kv["codec_type"];
        if (type == "video" && !haveVideo) {
            haveVideo = true;
            info.codec = kv["codec_name"];
            info.width = std::atoi(kv["width"].c_str());
            info.height = std::atoi(kv["height"].c_str());
            std::string rate = kv["avg_frame_rate"];
            if (parseRate(rate) <= 0) rate = kv["r_frame_rate"];
            if (parseRate(rate) > 0) {
                info.fps = parseRate(rate);
                info.fpsRational = rate;
            }
            info.frames = std::atoll(kv["nb_frames"].c_str());
        } else if (type == "audio") {
            info.hasAudio = true;
        } else if (type.empty() && kv.count("duration")) {
            info.duration = std::atof(kv["duration"].c_str());
        }
    }
    if (!haveVideo) throw Error(MP_ERR_FORMAT, "'" + path + "' has no image or video stream");
    checkDimensions(info.width, info.height, path);
    if (info.frames <= 0 && info.duration > 0 && info.fps > 0)
        info.frames = static_cast<long long>(info.duration * info.fps + 0.5);
    return info;
}

Image loadImage(const std::string& path)
{
    Image image;
    const int rc = mpc_image_load(path.c_str(), &image.raw());
    if (rc == MP_OK) return image;
    if (rc != MP_ERR_UNSUPPORTED) throw Error(rc, "cannot read '" + path + "'");
    return loadViaFfmpeg(path);
}

void saveImage(const std::string& path, const Image& image)
{
    const int rc = mpc_image_save(path.c_str(), &image.raw());
    if (rc == MP_OK) return;
    if (rc != MP_ERR_UNSUPPORTED) throw Error(rc, "cannot write '" + path + "'");
    saveViaFfmpeg(path, image);
}

void processImage(const std::string& input, const std::string& output, const Pipeline& pipeline)
{
    Image image = loadImage(input);
    pipeline.apply(image.raw());
    saveImage(output, image);
}

void processVideo(const std::string& input, const std::string& output, const Pipeline& pipeline,
                  const VideoOptions& options)
{
    const MediaInfo info = probe(input);
    const int threads = options.threads > 0
                            ? options.threads
                            : static_cast<int>(std::max(1u, std::thread::hardware_concurrency()));

    Subprocess decoder({"ffmpeg", "-v", "error", "-nostdin", "-i", safePath(input),
                        "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"},
                       Subprocess::Direction::ReadFromChild);
    Subprocess encoder(encoderArgs(info, input, output), Subprocess::Direction::WriteToChild);

    std::vector<Image> batch;
    for (int i = 0; i < threads; ++i) batch.emplace_back(info.width, info.height);
    const std::size_t frameBytes = batch[0].bytes();

    long long done = 0;
    bool cancelled = false;
    for (;;) {
        int count = 0;
        while (count < threads && decoder.readExact(batch[count].data(), frameBytes)) ++count;
        if (count == 0) break;

        // Every frame of the batch is filtered on its own thread.
        std::vector<std::exception_ptr> errors(count);
        std::vector<std::thread> workers;
        auto work = [&](int i) {
            try {
                pipeline.apply(batch[i].raw());
            } catch (...) {
                errors[i] = std::current_exception();
            }
        };
        for (int i = 1; i < count; ++i) workers.emplace_back(work, i);
        work(0);
        for (auto& t : workers) t.join();
        for (auto& e : errors)
            if (e) std::rethrow_exception(e);

        for (int i = 0; i < count; ++i)
            if (!encoder.writeAll(batch[i].data(), frameBytes))
                throw Error(MP_ERR_PROCESS, "the ffmpeg encoder stopped - check the output path and format");

        done += count;
        if (options.progress && !options.progress(done, std::max(info.frames, done))) {
            cancelled = true;
            break;
        }
        if (count < threads) break;
    }

    if (cancelled) {
        decoder.terminate();
        decoder.finish();
        encoder.finish();
        throw Error(MP_ERR_CANCELLED, "cancelled after " + std::to_string(done) + " frames");
    }
    const int decStatus = decoder.finish();
    const int encStatus = encoder.finish();
    if (decStatus != 0) throw Error(MP_ERR_PROCESS, "ffmpeg could not decode '" + input + "'");
    if (encStatus != 0) throw Error(MP_ERR_PROCESS, "ffmpeg could not encode '" + output + "'");
    if (done == 0) throw Error(MP_ERR_FORMAT, "'" + input + "' contains no frames");
}

} // namespace mp
