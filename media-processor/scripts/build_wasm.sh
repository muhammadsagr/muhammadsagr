#!/usr/bin/env bash
# Compiles the C filters + the C++ wasm layer to build/wasm/mediacore.wasm
# (standalone: no JavaScript glue), then inlines it into web/index.html.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$ROOT/build/wasm"
emcc -O3 -std=c99 -I"$ROOT/native/c" -I"$ROOT/native/include" -c "$ROOT/native/c/image.c"   -o "$ROOT/build/wasm/image.o"
emcc -O3 -std=c99 -I"$ROOT/native/c" -I"$ROOT/native/include" -c "$ROOT/native/c/filters.c" -o "$ROOT/build/wasm/filters.o"
emcc -O3 -std=c++17 -fno-exceptions -fno-rtti -I"$ROOT/native/c" -I"$ROOT/native/include" \
     "$ROOT/native/wasm/mediacore_wasm.cpp" "$ROOT/build/wasm/image.o" "$ROOT/build/wasm/filters.o" \
     -s STANDALONE_WASM=1 -s ALLOW_MEMORY_GROWTH=1 -s INITIAL_MEMORY=33554432 -s FILESYSTEM=0 \
     --no-entry -o "$ROOT/build/wasm/mediacore.wasm"
python3 - "$ROOT" <<'PY'
import base64, sys, pathlib
root = pathlib.Path(sys.argv[1])
wasm = (root / "build/wasm/mediacore.wasm").read_bytes()
src = (root / "web/app.html").read_text(encoding="utf-8")
assert "__MEDIACORE_WASM__" in src
(root / "web/index.html").write_text(src.replace("__MEDIACORE_WASM__", base64.b64encode(wasm).decode()), encoding="utf-8")
print(f"mediacore.wasm: {len(wasm)} bytes -> web/index.html")
PY
