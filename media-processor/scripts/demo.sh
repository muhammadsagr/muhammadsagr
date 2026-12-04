#!/usr/bin/env bash
# Builds the three layers, generates sample media with ffmpeg and runs every command.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/demo-output"
export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1

echo "==> 1/3  C + C++  (CMake)"
cmake -S "$ROOT" -B "$ROOT/build" -DCMAKE_BUILD_TYPE=Release > /dev/null
cmake --build "$ROOT/build" -j > /dev/null
(cd "$ROOT/build" && ctest --output-on-failure)

echo "==> 2/3  C#  (.NET)"
dotnet build "$ROOT/dotnet/MediaStudio" -c Release -v quiet -nologo > /dev/null
APP="$ROOT/dotnet/MediaStudio/bin/Release/net8.0/mediastudio"

echo "==> 3/3  Demo"
mkdir -p "$OUT/samples/photos"
ffmpeg -v error -y -f lavfi -i "testsrc2=size=640x360:rate=30" -f lavfi -i "sine=frequency=330" \
       -t 4 -c:v libx264 -pix_fmt yuv420p -c:a aac "$OUT/samples/clip.mp4"
ffmpeg -v error -y -f lavfi -i "mandelbrot=size=640x480" -frames:v 1 "$OUT/samples/photo.png"
for i in 1 2 3 4; do
  ffmpeg -v error -y -f lavfi -i "testsrc2=size=320x240" -ss "$i" -frames:v 1 "$OUT/samples/photos/frame$i.jpg"
done

"$APP" filters
"$APP" info "$OUT/samples/clip.mp4"
"$APP" image "$OUT/samples/photo.png" "$OUT/photo_vintage.jpg" "@vintage"
"$APP" image "$OUT/samples/photo.png" "$OUT/photo_sketch.png"  "@sketch"
"$APP" image "$OUT/samples/photo.png" "$OUT/photo_custom.bmp"  "saturation:1.6,pixelate:6,vignette:0.5"
"$APP" video "$OUT/samples/clip.mp4"  "$OUT/clip_noir.mp4"     "@noir"
"$APP" batch "$OUT/samples/photos"    "$OUT/photos_comic"      "@comic" --format png
"$APP" info  "$OUT/clip_noir.mp4"

echo
echo "Results are in $OUT"
