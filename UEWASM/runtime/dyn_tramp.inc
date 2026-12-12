/* Each cached call site has a CPU-only signature. These wrappers capture the
   immutable thunk index while sharing the x86 and x64 calling convention code. */
#define DYN_ROW(M, block) \
    M(block, 0) M(block, 1) M(block, 2) M(block, 3) M(block, 4) M(block, 5) M(block, 6) M(block, 7) \
    M(block, 8) M(block, 9) M(block, a) M(block, b) M(block, c) M(block, d) M(block, e) M(block, f)
#define DYN_BLOCK(M, high) \
    DYN_ROW(M, high##0) DYN_ROW(M, high##1) DYN_ROW(M, high##2) DYN_ROW(M, high##3) \
    DYN_ROW(M, high##4) DYN_ROW(M, high##5) DYN_ROW(M, high##6) DYN_ROW(M, high##7) \
    DYN_ROW(M, high##8) DYN_ROW(M, high##9) DYN_ROW(M, high##a) DYN_ROW(M, high##b) \
    DYN_ROW(M, high##c) DYN_ROW(M, high##d) DYN_ROW(M, high##e) DYN_ROW(M, high##f)
#define DYN_ENTRIES(M) \
    DYN_BLOCK(M, 0) DYN_BLOCK(M, 1) DYN_BLOCK(M, 2) DYN_BLOCK(M, 3) \
    DYN_BLOCK(M, 4) DYN_BLOCK(M, 5) DYN_BLOCK(M, 6) DYN_BLOCK(M, 7)
#define DYN_WRAPPER(block, low) static void dyn_t##block##low(CPU* c) { dyn_call(c, 0x##block##low); }
DYN_ENTRIES(DYN_WRAPPER)
#define DYN_POINTER(block, low) dyn_t##block##low,
static const GuestFn dyn_tramp[] = { DYN_ENTRIES(DYN_POINTER) };
#define DYN_TRAMPS (sizeof dyn_tramp / sizeof dyn_tramp[0])
#undef DYN_POINTER
#undef DYN_WRAPPER
#undef DYN_ENTRIES
#undef DYN_BLOCK
#undef DYN_ROW
