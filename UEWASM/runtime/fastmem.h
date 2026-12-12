/* memcmp 16 bytes a step: the C library's compares a byte at a time, and the GPU layer compares megabytes a frame
   (constant buffers rewritten with the same contents) */
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#ifdef __wasm_simd128__
#include <wasm_simd128.h>
#endif

static inline int fast_memcmp(const void* a, const void* b, size_t n)
{
    const uint8_t *p = a, *q = b;
#ifdef __wasm_simd128__
    while (n >= 16) {
        if (wasm_v128_any_true(wasm_v128_xor(wasm_v128_load(p), wasm_v128_load(q)))) break;
        p += 16; q += 16; n -= 16;
    }
#else
    while (n >= 8) {
        uint64_t x, y;
        memcpy(&x, p, 8); memcpy(&y, q, 8);
        if (x != y) break;
        p += 8; q += 8; n -= 8;
    }
#endif
    for (; n; n--, p++, q++) if (*p != *q) return *p - *q;
    return 0;
}

/* the first and last differing bytes of two buffers in [lo, hi): dynamic-buffer uploads compare a whole mapped buffer
   with its shadow (megabytes a frame), so 64 bytes a step with SIMD where there is any; diff_lo returns hi when equal */
static inline uint32_t diff_lo(const uint8_t* a, const uint8_t* b, uint32_t lo, uint32_t hi)
{
#ifdef __wasm_simd128__
    while (lo < hi && hi - lo >= 64) {
        v128_t x = wasm_v128_xor(wasm_v128_load(a + lo), wasm_v128_load(b + lo));
        x = wasm_v128_or(x, wasm_v128_xor(wasm_v128_load(a + lo + 16), wasm_v128_load(b + lo + 16)));
        x = wasm_v128_or(x, wasm_v128_xor(wasm_v128_load(a + lo + 32), wasm_v128_load(b + lo + 32)));
        x = wasm_v128_or(x, wasm_v128_xor(wasm_v128_load(a + lo + 48), wasm_v128_load(b + lo + 48)));
        if (wasm_v128_any_true(x)) break;
        lo += 64;
    }
#endif
    while (lo < hi && hi - lo >= 8 && !memcmp(a + lo, b + lo, 8)) lo += 8;
    while (lo < hi && a[lo] == b[lo]) lo++;
    return lo;
}
static inline uint32_t diff_hi(const uint8_t* a, const uint8_t* b, uint32_t lo, uint32_t hi)
{
#ifdef __wasm_simd128__
    while (lo < hi && hi - lo >= 64) {
        v128_t x = wasm_v128_xor(wasm_v128_load(a + hi - 64), wasm_v128_load(b + hi - 64));
        x = wasm_v128_or(x, wasm_v128_xor(wasm_v128_load(a + hi - 48), wasm_v128_load(b + hi - 48)));
        x = wasm_v128_or(x, wasm_v128_xor(wasm_v128_load(a + hi - 32), wasm_v128_load(b + hi - 32)));
        x = wasm_v128_or(x, wasm_v128_xor(wasm_v128_load(a + hi - 16), wasm_v128_load(b + hi - 16)));
        if (wasm_v128_any_true(x)) break;
        hi -= 64;
    }
#endif
    while (lo < hi && hi - lo >= 8 && !memcmp(a + hi - 8, b + hi - 8, 8)) hi -= 8;
    while (hi > lo && a[hi - 1] == b[hi - 1]) hi--;
    return hi;
}
