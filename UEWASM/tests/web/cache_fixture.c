/* Exercise the real Emscripten filesystem, Wasm metadata and buffer helpers
   with a small synthetic manifest. No game files are needed. */
#include "fastmem.h"
#include "sched.h"
#include <emscripten.h>
#include <stdio.h>
#include <stdlib.h>

#define CHECK(cond) do { if (!(cond)) { fprintf(stderr, "failed at %d: %s\n", __LINE__, #cond); exit(1); } } while (0)

void host_remote_init(void);
FILE* host_fopen(const char*, const char*);
int host_query_flag(const char* name) { (void)name; return 0; }
void sched_name_check(SchedCheck fn, const char* desc, void (*detail)(GThread*, char*, int)) {}
GThread* sched_current(void) { abort(); }
CPU* sched_current_cpu(void) { abort(); }
int sched_block_ext(CPU* c, SchedCheck fn, uint64_t t) { abort(); }

EM_JS(void, setup_files, (), {
    Module.calls = 0;
    Module.uewFiles = {
        byPath: new Map([["/game/foo.pkg", {id:0, size:9876543210, mtime:12345}]]),
        dirs: new Map([["/game", new Map()]]),
        lookup: function(p) {
            Module.calls++;
            if (p === "/game/" + String.fromCharCode(233)) return {id:1, size:7, mtime:9};
            return null;
        }
    };
});

static void files(void)
{
    setup_files();
    host_remote_init();
    HostStat st;
    CHECK(host_stat("/Game//FOO.pkg/", &st) && !st.is_dir && st.size == 9876543210ull && st.mtime == 12345);
    CHECK(host_stat("\\game\\", &st) && st.is_dir && !st.size);
    CHECK(!host_stat("/game/missing", &st));
    CHECK(EM_ASM_INT({return Module.calls;}) == 0);
    CHECK(host_stat("/game/\xc3\xa9", &st) && st.size == 7 && st.mtime == 9);
    CHECK(EM_ASM_INT({return Module.calls;}) == 1);
    CHECK(!host_stat("/save", &st));
    CHECK(host_mkdir("/save"));
    CHECK(host_stat("/save", &st) && st.is_dir);
    CHECK(!host_stat("/save/foo", &st));
    CHECK(!host_stat("/save/foo", &st));
    FILE* f = host_fopen("/save/foo", "wb");
    CHECK(f && fwrite("test", 1, 4, f) == 4 && !fclose(f));
    CHECK(host_stat("/save/foo", &st) && st.size == 4);
    CHECK(!host_stat("/save/renamed", &st));
    CHECK(host_rename("/save/foo", "/save/renamed"));
    CHECK(host_stat("/save/renamed", &st) && st.size == 4);
    CHECK(!host_stat("/save/foo", &st));
    CHECK(host_remove("/save/renamed"));
    CHECK(!host_stat("/save/renamed", &st));
}

static void buffers(void)
{
    uint8_t a[300] = {0}, b[300] = {0};
    for (unsigned lo = 0; lo < 16; lo++) {
        for (unsigned hi = lo; hi <= lo + 257; hi++) {
            CHECK(diff_lo(a, b, lo, hi) == hi);
            CHECK(diff_hi(a, b, lo, hi) == lo);
            CHECK(!fast_memcmp(a + lo, b + lo, hi - lo));
            for (unsigned k = lo; k < hi; k++) {
                unsigned end = k + (hi - k - 1) / 2;
                b[k] = b[end] = 0x80;
                CHECK(diff_lo(a, b, lo, hi) == k);
                CHECK(diff_hi(a, b, lo, hi) == end + 1);
                CHECK(fast_memcmp(a + lo, b + lo, hi - lo) < 0);
                CHECK(fast_memcmp(b + lo, a + lo, hi - lo) > 0);
                b[k] = b[end] = 0;
            }
        }
    }
}

int main(void)
{
    files();
    buffers();
    puts("PASS manifest, local saves, buffer boundaries");
    return 0;
}
