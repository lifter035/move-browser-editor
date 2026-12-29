/*
 * Editor Link: shows move-browser-editor the notes of the clip you are editing, as they change.
 *
 * A Schwung audio effect that leaves the sound alone. While it is loaded, one low-priority thread copies the notes
 * Schwung has already decoded (move_model_edited_notes) into /dev/shm/move-editor-notes, where live.py reads them.
 * It only reads: nothing here writes to Move's or Schwung's data.
 *
 * The structs below are Schwung 1.12.0's (src/host/move_model.h; MIT License, Copyright (c) 2025-2026 Charles Vestal).
 * They are not a public interface, so on any other version the module does nothing but say so.
 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#ifndef LINK_FILE
#define LINK_FILE "/dev/shm/move-editor-notes"
#endif
#ifndef VERSION_FILE
#define VERSION_FILE "/data/UserData/schwung/host/version.txt"
#endif
#define SUPPORTED "1.12.0"
#define MAX_NOTES 1024 /* MM_NOTES_MAX */
#define TICK_MS 15     /* Schwung refreshes its copy every 20 ms */

typedef struct {
    int pitch; double start, dur; float vel; int64_t id;
    double pitch_offset;
    int pressure_first, pressure_count;
    float off_velocity, probability;
    int enabled;
} mm_note_t;
typedef struct { int valid, track, slot; uint64_t clip_id; uint32_t content_hash; int unreadable; } mm_clip_ref_t;
_Static_assert(sizeof(mm_note_t) == 72 && sizeof(mm_clip_ref_t) == 32, "must match Schwung 1.12.0");
typedef int (*edited_notes_fn)(int previous, const mm_note_t **notes, mm_clip_ref_t *ref);

typedef struct {
    uint32_t api_version;
    void *(*create_instance)(const char *, const char *);
    void (*destroy_instance)(void *);
    void (*process_block)(void *, int16_t *, int);
    void (*set_param)(void *, const char *, const char *);
    int (*get_param)(void *, const char *, char *, int);
    void (*on_midi)(void *, const uint8_t *, int, int);
} audio_fx_api_v2_t;

/* What live.py reads. Little-endian; `seq` is odd while it is being written. */
enum { ST_STARTING, ST_OK, ST_UNSUPPORTED };
typedef struct { int32_t pitch; float vel; double start, dur; float off_vel, probability; int32_t enabled, expression; } out_note_t;
typedef struct {
    char magic[8];
    uint32_t version;
    _Atomic uint32_t seq;
    uint32_t status;
    int32_t track, slot, count; /* -1: no clip, or its notes are unknown */
    uint32_t content_hash, rev;
    uint64_t clip_id;
    _Atomic uint64_t alive_ms; /* CLOCK_MONOTONIC */
    uint64_t reserved;
    out_note_t note[MAX_NOTES];
} link_t;
_Static_assert(sizeof(out_note_t) == 40 && offsetof(link_t, note) == 64, "live.py depends on this");

typedef struct { mm_clip_ref_t ref; int n; mm_note_t note[MAX_NOTES]; } take_t;

static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER; /* create/destroy only, never the audio thread */
static pthread_mutex_t g_wake_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_wake = PTHREAD_COND_INITIALIZER;
static pthread_t g_thread;
static int g_refs, g_running, g_stop;
static _Atomic int g_status = ST_STARTING;

static uint64_t now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u;
}

static int supported_version(void)
{
    char v[32] = "";
    FILE *f = fopen(VERSION_FILE, "r");
    if (!f) return 0;
    if (!fgets(v, sizeof v, f)) v[0] = 0;
    fclose(f);
    v[strcspn(v, " \r\n\t")] = 0;
    return strcmp(v, SUPPORTED) == 0;
}

/* Schwung's buffer is fixed memory, so this can read a half-written clip but never a bad address. */
static void take(edited_notes_fn fn, take_t *t)
{
    const mm_note_t *p = NULL;
    memset(&t->ref, 0, sizeof t->ref);
    int n = fn(0, &p, &t->ref);
    if (!p || n < 0 || n > MAX_NOTES || !t->ref.valid) { t->n = -1; memset(&t->ref, 0, sizeof t->ref); return; }
    t->n = n;
    memcpy(t->note, p, sizeof(mm_note_t) * (size_t)n);
}

static int same(const take_t *a, const take_t *b)
{
    return a->n == b->n && a->ref.clip_id == b->ref.clip_id && a->ref.content_hash == b->ref.content_hash &&
           a->ref.track == b->ref.track && a->ref.slot == b->ref.slot &&
           (a->n <= 0 || memcmp(a->note, b->note, sizeof(mm_note_t) * (size_t)a->n) == 0);
}

static void begin(link_t *l) { atomic_fetch_add_explicit(&l->seq, 1, memory_order_acq_rel); atomic_thread_fence(memory_order_seq_cst); }
static void end(link_t *l) { atomic_fetch_add_explicit(&l->seq, 1, memory_order_release); }

static void publish(link_t *l, const take_t *t)
{
    begin(l);
    l->status = ST_OK;
    l->count = t->n;
    l->track = t->n < 0 ? -1 : t->ref.track;
    l->slot = t->n < 0 ? -1 : t->ref.slot;
    l->clip_id = t->ref.clip_id;
    l->content_hash = t->ref.content_hash;
    l->rev++;
    for (int i = 0; i < t->n; i++) {
        const mm_note_t *a = &t->note[i];
        l->note[i] = (out_note_t){ a->pitch, a->vel, a->start, a->dur, a->off_velocity, a->probability, a->enabled,
                                   a->pressure_count > 0 || a->pitch_offset != 0 };
    }
    end(l);
}

/* 1 = asked to stop */
static int wait_tick(int ms)
{
    /* The monotonic clock: Move sets its wall clock from the network, and a step back must not stall this. */
#ifdef __linux__
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    ts.tv_nsec += (long)ms * 1000000L;
    if (ts.tv_nsec >= 1000000000L) { ts.tv_sec++; ts.tv_nsec -= 1000000000L; }
    pthread_mutex_lock(&g_wake_mu);
    if (!g_stop) pthread_cond_clockwait(&g_wake, &g_wake_mu, CLOCK_MONOTONIC, &ts);
#else
    struct timespec ts = { 0, (long)ms * 1000000L };
    pthread_mutex_lock(&g_wake_mu);
    if (!g_stop) pthread_cond_timedwait_relative_np(&g_wake, &g_wake_mu, &ts);
#endif
    int stop = g_stop;
    pthread_mutex_unlock(&g_wake_mu);
    return stop;
}

static void *worker(void *arg)
{
    (void)arg;
#ifdef __linux__
    struct sched_param sp = { .sched_priority = 0 };
    sched_setscheduler(0, SCHED_OTHER, &sp); /* first: never compete with the audio thread */
    cpu_set_t set;
    CPU_ZERO(&set); CPU_SET(0, &set); CPU_SET(1, &set); CPU_SET(2, &set); /* core 3 is audio */
    sched_setaffinity(0, sizeof set, &set);
    pthread_setname_np(pthread_self(), "editor-link");
#endif
    link_t *l = MAP_FAILED;
    take_t *t = calloc(3, sizeof *t); /* this read, the last one, the published one */
    int fd = open(LINK_FILE, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0644);
    if (t && fd >= 0 && ftruncate(fd, sizeof(link_t)) == 0)
        l = mmap(NULL, sizeof(link_t), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (fd >= 0) close(fd);
    if (l == MAP_FAILED) { free(t); return NULL; }

    edited_notes_fn fn = supported_version() ? (edited_notes_fn)dlsym(RTLD_DEFAULT, "move_model_edited_notes") : NULL;
    atomic_store(&l->seq, 1);
    memcpy(l->magic, "MVEDLNK", 8);
    l->version = 1;
    l->status = fn ? ST_STARTING : ST_UNSUPPORTED;
    l->track = l->slot = l->count = -1;
    l->clip_id = 0; l->content_hash = 0; l->rev = 0;
    end(l);
    atomic_store(&g_status, fn ? ST_OK : ST_UNSUPPORTED);

    take_t *now = &t[0], *last = &t[1], *out = &t[2];
    last->n = out->n = -2; /* matches nothing */
    do {
        if (fn) {
            take(fn, now);
            /* Schwung may be writing while we read: only believe what two reads in a row agree on. */
            if (same(now, last) && !same(now, out)) {
                publish(l, now);
                *out = *now;
            }
            take_t *x = last; last = now; now = x;
        }
        atomic_store_explicit(&l->alive_ms, now_ms(), memory_order_release);
    } while (!wait_tick(fn ? TICK_MS : 500));

    atomic_store(&l->alive_ms, 0);
    munmap(l, sizeof *l);
    unlink(LINK_FILE);
    free(t);
    return NULL;
}

static void *create_instance(const char *dir, const char *config)
{
    (void)dir; (void)config;
    pthread_mutex_lock(&g_mu);
    if (g_refs++ == 0) {
        sigset_t all, old;
        g_stop = 0;
        sigfillset(&all); /* Move's signals stay with Move's threads */
        pthread_sigmask(SIG_SETMASK, &all, &old);
        g_running = pthread_create(&g_thread, NULL, worker, NULL) == 0;
        pthread_sigmask(SIG_SETMASK, &old, NULL);
    }
    pthread_mutex_unlock(&g_mu);
    return &g_refs;
}

static void destroy_instance(void *inst)
{
    (void)inst;
    pthread_mutex_lock(&g_mu);
    if (g_refs > 0 && --g_refs == 0 && g_running) {
        pthread_mutex_lock(&g_wake_mu);
        g_stop = 1;
        pthread_cond_signal(&g_wake);
        pthread_mutex_unlock(&g_wake_mu);
        pthread_join(g_thread, NULL); /* our code is about to be unloaded */
        g_running = 0;
    }
    pthread_mutex_unlock(&g_mu);
}

static void process_block(void *inst, int16_t *audio, int frames) { (void)inst; (void)audio; (void)frames; }
static void set_param(void *inst, const char *key, const char *val) { (void)inst; (void)key; (void)val; }

static int get_param(void *inst, const char *key, char *buf, int len)
{
    (void)inst;
    const char *s = NULL;
    if (!key || !buf || len <= 0) return -1;
    if (!strcmp(key, "state")) s = "{}";
    else if (!strcmp(key, "status")) s = atomic_load(&g_status) == ST_UNSUPPORTED ? "Needs Schwung " SUPPORTED : "Running";
    if (!s) return -1;
    int n = snprintf(buf, (size_t)len, "%s", s);
    return n < len ? n : len - 1;
}

__attribute__((visibility("default")))
audio_fx_api_v2_t *move_audio_fx_init_v2(const void *host)
{
    static audio_fx_api_v2_t api = { 2, create_instance, destroy_instance, process_block, set_param, get_param, NULL };
    (void)host;
    return &api;
}
