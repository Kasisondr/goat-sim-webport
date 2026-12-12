/* Read-only game files served over HTTP (web builds). The index and block cache live in uew_files.js. */
#define _GNU_SOURCE
#include "host.h"
#include "sched.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef __EMSCRIPTEN__
#include <emscripten.h>
#include <emscripten/threading.h>
#include <sys/types.h>

EM_JS_DEPS(uew_remote, "$stringToNewUTF8,$UTF8ToString");
int uew_rf_find(const char* path, double* size, double* mtime);
/* The HTTP manifest is fixed before main starts. Keep its normalized metadata
   in Wasm so a worker can probe a package without synchronously calling JS.
   Actual bytes and any file overrides still come from the normal file cache. */
EM_JS(char*, remote_manifest, (), {
    const f = Module.uewFiles;
    if (!f || !f.byPath || !f.byPath.size || !f.dirs || f.byPath.size + f.dirs.size > 100000) return 0;
    const records = [];
    for (const [path, file] of f.byPath) {
        records.push([file.id, file.size || 0, file.mtime || 0, path].join("\t"));
    }
    for (const path of f.dirs.keys()) {
        if (!f.byPath.has(path)) records.push("-1\t0\t0\t" + path);
    }
    return stringToNewUTF8(records.join("\n"));
});

typedef struct { char* path; double size, mtime; int id; } RemoteEntry;
static RemoteEntry* entries;
static uint32_t entry_mask;
static uint32_t path_hash(const char* p)
{
    uint32_t h = 2166136261u;
    while (*p) h = (h ^ (uint8_t)*p++) * 16777619u;
    return h;
}

void host_remote_init(void)
{
    if (entries || host_query_flag("noindexcache")) return;
    char* records = remote_manifest();
    if (!records) return;
    uint32_t n = 1, cap = 8;
    for (char* p = records; *p; p++) if (*p == '\n') n++;
    while (cap < n * 2) cap <<= 1;
    RemoteEntry* tab = calloc(cap, sizeof *tab);
    if (!tab) { free(records); return; }
    char* next;
    for (char* p = records; p; p = next) {
        next = strchr(p, '\n');
        if (next) *next++ = 0;
        char* end;
        int id = (int)strtol(p, &end, 10);
        if (*end != '\t') goto invalid;
        double size = strtod(end + 1, &end);
        if (*end != '\t') goto invalid;
        double mtime = strtod(end + 1, &end);
        if (*end != '\t') goto invalid;
        char* path = end + 1;
        uint32_t k = path_hash(path) & (cap - 1);
        while (tab[k].path) k = (k + 1) & (cap - 1);
        tab[k] = (RemoteEntry){path, size, mtime, id};
    }
    /* Each key points into records. The table lives as long as the module. */
    entries = tab;
    entry_mask = cap - 1;
    void host_enable_path_cache(void);
    if (!host_query_flag("nostatcache")) host_enable_path_cache();
    return;
invalid:
    free(tab);
    free(records);
}

static int remote_find(const char* path, double* size, double* mtime)
{
    if (!entries) return uew_rf_find(path, size, mtime);
    /* Match uew_files.js norm() on ASCII. Keep JS's Unicode case folding for
       non-ASCII paths, and fall back on oversized input rather than truncate. */
    char key[1200];
    size_t n = 0;
    for (const uint8_t* p = (const uint8_t*)path; *p; p++) {
        unsigned ch = *p;
        if (ch >= 128 || n == sizeof key - 1) return uew_rf_find(path, size, mtime);
        if (ch == '\\') ch = '/';
        if (ch == '/' && n && key[n - 1] == '/') continue;
        key[n++] = (char)(ch >= 'A' && ch <= 'Z' ? ch + ('a' - 'A') : ch);
    }
    if (n && key[n - 1] == '/') n--;
    key[n] = 0;
    uint32_t k = path_hash(key) & entry_mask;
    while (entries[k].path) {
        RemoteEntry* e = &entries[k];
        if (!strcmp(key, e->path)) {
            *size = e->size;
            *mtime = e->mtime;
            return e->id;
        }
        k = (k + 1) & entry_mask;
    }
    return -2;
}
char* uew_rf_list(const char* path);
int uew_rf_read_cached(int id, double off, int len, uint8_t* dst);
EM_ASYNC_JS(int, uew_rf_read, (int id, double off, int len, uint8_t* dst), {
    return await Module.uewFiles.read(id, off, len, dst);
});
void uew_rf_start(int id, double off, int len);
int uew_rf_ready(int id, double off, int len);
static int rf_ready(GThread* t) { return uew_rf_ready((int)t->block_a, (double)t->block_b, (int)t->block_n); }
INIT_FN(rf_names) { sched_name_check(rf_ready, "file download", NULL); }

typedef struct { int id; uint64_t size, pos; } RFile;

static ssize_t rf_read(void* p, char* buf, size_t n)
{
    RFile* f = p;
    if (f->pos >= f->size) return 0;
    if (n > f->size - f->pos) n = (size_t)(f->size - f->pos);
    int r = uew_rf_read_cached(f->id, (double)f->pos, (int)n, (uint8_t*)buf);
    if (r < 0 && n) {
        /* only this thread waits for the download; the others keep running */
        GThread* t = sched_current();
        uew_rf_start(f->id, (double)f->pos, (int)n);
        t->block_a = (uint64_t)f->id;
        t->block_b = f->pos;
        t->block_n = (uint32_t)n;
        sched_block_ext(sched_current_cpu(), rf_ready, ~0ull);
        r = uew_rf_read_cached(f->id, (double)f->pos, (int)n, (uint8_t*)buf);
    }
#ifdef UEW_THREADS
    /* the waiting read runs in the page's file cache, which only the page's thread can reach */
    if (r < 0 && !emscripten_is_main_runtime_thread()) return -1;
#endif
    if (r < 0) r = uew_rf_read(f->id, (double)f->pos, (int)n, (uint8_t*)buf);
    if (r < 0) return -1;
    f->pos += (uint64_t)r;
    return r;
}

static int rf_seek(void* p, off_t* off, int whence)
{
    RFile* f = p;
    int64_t base = whence == SEEK_SET ? 0 : whence == SEEK_CUR ? (int64_t)f->pos : (int64_t)f->size;
    int64_t np = base + (int64_t)*off;
    if (np < 0) return -1;
    f->pos = (uint64_t)np;
    *off = (off_t)np;
    return 0;
}

static int rf_close(void* p) { free(p); return 0; }

int host_remote_stat(const char* path, HostStat* st)
{
    double size, mtime;
    int id = remote_find(path, &size, &mtime);
    if (id == -2) return -1;
    st->is_dir = id == -1;
    st->size = (uint64_t)size;
    st->mtime = (uint64_t)mtime;
    return 1;
}

int host_remote_list(const char* path, void (*cb)(void* ctx, const char* name, int is_dir, uint64_t size, uint64_t mtime), void* ctx)
{
    char* s = uew_rf_list(path);
    if (!s) return -1;
    /* name \t dir \t size \t mtime \n */
    for (char* line = s; *line;) {
        char* end = strchr(line, '\n');
        if (end) *end = 0;
        char* t1 = strchr(line, '\t');
        if (t1) {
            *t1 = 0;
            int dir = t1[1] == '1';
            char* t2 = strchr(t1 + 1, '\t');
            uint64_t size = t2 ? strtoull(t2 + 1, &t2, 10) : 0;
            uint64_t mtime = t2 && *t2 ? strtoull(t2 + 1, NULL, 10) : 0;
            cb(ctx, line, dir, size, mtime);
        }
        if (!end) break;
        line = end + 1;
    }
    free(s);
    return 1;
}

FILE* host_fopen(const char* path, const char* mode)
{
    double size, mtime;
    int id = remote_find(path, &size, &mtime);
    if (id < 0) {
        FILE* local = fopen(path, mode);
        if (local && (*mode == 'w' || *mode == 'a')) host_path_created();
        return local;
    }
    if (strchr(mode, 'w') || strchr(mode, '+') || strchr(mode, 'a')) return NULL;
    RFile* f = calloc(1, sizeof *f);
    f->id = id;
    f->size = (uint64_t)size;
    cookie_io_functions_t io = { rf_read, NULL, rf_seek, rf_close };
    FILE* fp = fopencookie(f, "rb", io);
    if (!fp) { free(f); return NULL; }
    setvbuf(fp, NULL, _IONBF, 0);
    return fp;
}
#else
int host_remote_stat(const char* path, HostStat* st) { (void)path; (void)st; return -1; }
int host_remote_list(const char* path, void (*cb)(void*, const char*, int, uint64_t, uint64_t), void* ctx) { (void)path; (void)cb; (void)ctx; return -1; }
FILE* host_fopen(const char* path, const char* mode) { return fopen(path, mode); }
#endif
