"""The renderer takes the dma-buf-only route for guest memory (a driver with no host-pointer import: Borealis on Apple's GPUs
under Asahi) only when every pool can get in (gpu/vk/vk_memory.cpp, dma_buf_route).

A pool larger than one dma-buf may be (udmabuf's size_limit_mb, 64 MB unless raised; RX_VK_DMABUF_PIECE_MB smaller) is
several dma-bufs bound into a sparse buffer. Without sparse binding such a pool was never imported, and nothing was drawn
from it, though the renderer had started (review of #2692). The route is taken with sparse binding, or without it where
udmabuf's limit holds the whole guest window; else start-up says what is missing.

The check cuts dma_buf_route (and the udmabuf helpers it reads, where they are) out of vk_memory.cpp and runs it against
a stand-in device, /dev/udmabuf and limit file:

    python -I -B tests/test_dma_buf_route.py [--cxx g++]
"""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))   # (tests/srccut.py: python -I leaves this folder off the path)
from srccut import block   # noqa: E402

RUN_ALL_ARGS = ["--cxx", "{cxx}"]
RUN_ALL_SKIP = {"windows": "the Linux dma-buf route (POSIX file descriptors, /dev/udmabuf)"}
ROOT = Path(__file__).resolve().parents[1]

FIXTURE = r'''
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <unistd.h>
#define __linux__ 1
enum VkDriverId { VK_DRIVER_ID_MESA_RADV = 3, VK_DRIVER_ID_NVIDIA_PROPRIETARY = 4 };
struct { bool dma_buf_import = true, sparse_buffers = false; VkDriverId driver_id = VK_DRIVER_ID_MESA_RADV; } dev;
void* vkGetMemoryFdPropertiesKHR = (void*)1;
bool env_on(const char*) { return false; }
// (the game's settings as the run started: dmabuf_piece_mb, RX_VK_DMABUF_PIECE_MB's setting; 0 Auto)
struct StartSettings { int32_t dmabuf_piece_mb = 0; } start_settings;
const StartSettings& settings_start() { return start_settings; }
static int memfd() { return 3; }
#define RTLD_DEFAULT nullptr
static void* fixture_dlsym(void*, const char* name) { return strcmp(name, "hos_posix_guest_memfd") ? nullptr : (void*)memfd; }
#define dlsym fixture_dlsym
static bool udmabuf_there = true;
static int fixture_open(const char* path, int) { return udmabuf_there && !strcmp(path, "/dev/udmabuf") ? 7 : -1; }
static int fixture_close(int) { return 0; }
#define open fixture_open
#define close fixture_close
static const char* limit_text = nullptr;   // (nullptr: the limit file can't be read, as in a container)
static FILE* fixture_fopen(const char* path, const char*) {
    if (strcmp(path, "/sys/module/udmabuf/parameters/size_limit_mb") || !limit_text) return nullptr;
    return fmemopen((void*)limit_text, strlen(limit_text), "r");
}
#define fopen fixture_fopen
struct { uint64_t guest_size() const { return 512ull << 30; } } host_obj, *host = &host_obj;   // (a 512 GB guest window)

@@CODE@@

#undef open
#undef close
#undef fopen
static int failures = 0;
static void expect(const char* what, bool sparse, const char* limit, const char* piece_mb, bool want) {
    dev.sparse_buffers = sparse, limit_text = limit;
    start_settings.dmabuf_piece_mb = piece_mb ? std::atoi(piece_mb) : 0;
    const bool got = dma_buf_route();
    if (got != want) {
        std::fprintf(stderr, "FAIL %s: the route %s, should %s\n", what, got ? "taken" : "refused", want ? "be taken" : "not be");
        failures++;
    }
}
int main() {
    // (the review's case: no sparse binding, pools larger than a dma-buf: refused, not started with pools that never get in)
    expect("no sparse binding, udmabuf's 64 MB", false, "64\n", nullptr, false);
    expect("no sparse binding, limit file unreadable (64 MB assumed)", false, nullptr, nullptr, false);
    expect("no sparse binding, a 16 GB limit under a 512 GB window", false, "16384\n", nullptr, false);
    // (no sparse binding, but one dma-buf may hold the whole window: an Apple M5 under Asahi, size_limit_mb 2147483647)
    expect("no sparse binding, a limit past the window", false, "2147483647\n", nullptr, true);
    expect("... but RX_VK_DMABUF_PIECE_MB=16 makes pieces of 16 MB", false, "2147483647\n", "16", false);
    // (sparse binding: larger pools are pieces in a sparse buffer, whatever the limit)
    expect("sparse binding, 64 MB", true, "64\n", nullptr, true);
    expect("sparse binding, limit file unreadable", true, nullptr, nullptr, true);
    // (as before: no route without /dev/udmabuf, or on NVIDIA's driver)
    udmabuf_there = false;
    expect("no /dev/udmabuf", true, "64\n", nullptr, false);
    udmabuf_there = true;
    dev.driver_id = VK_DRIVER_ID_NVIDIA_PROPRIETARY;
    expect("NVIDIA's driver", true, "64\n", nullptr, false);
    if (failures) return 1;
    std::puts("PASS: the dma-buf-only route only where every pool gets in: sparse binding, or udmabuf's limit past the "
              "guest window; not with smaller pieces, an unreadable limit, no /dev/udmabuf or on NVIDIA's driver");
    return 0;
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cxx", default="g++")
    args = parser.parse_args()
    source = (ROOT / "gpu/vk/vk_memory.cpp").read_text(encoding="utf-8")
    helpers = [block(source, m) for m in ("uint64_t udmabuf_limit_bytes(", "uint64_t udmabuf_piece_bytes(") if m in source]
    code = "\n\n".join(helpers + [block(source, "static bool dma_buf_route(")])
    with tempfile.TemporaryDirectory(prefix="dma-buf-route-") as tmp:
        cpp, exe = Path(tmp) / "fixture.cpp", Path(tmp) / "fixture"
        cpp.write_text(FIXTURE.replace("@@CODE@@", code), encoding="utf-8")
        subprocess.run([args.cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function", "-Wno-unused-variable", str(cpp), "-o",
                        str(exe)], check=True, timeout=120)
        subprocess.run([str(exe)], check=True, timeout=30)


if __name__ == "__main__":
    main()
