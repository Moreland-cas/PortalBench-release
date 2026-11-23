/* Optional CPU-count compatibility shim for the 32-bit Source engine.
 *
 * Build and opt-in instructions: docs/game_packaging.md.
 * This is not required for every game build or host. It does not patch game files.
 *
 * FAKE_N caps sysconf/get_nprocs/sched_getaffinity results. Reads of
 * /proc/cpuinfo are redirected to PBENCH_FAKE_CPUINFO when explicitly configured.
 * Generate exactly FAKE_N processor blocks on a host with enough CPUs. Do not
 * change the fake file count independently of this constant.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <sched.h>
#include <stdarg.h>
#include <stddef.h>
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/sysinfo.h>

static const long FAKE_N = 8;

static const char *redirect_cpuinfo(const char *path)
{
    if (path && strcmp(path, "/proc/cpuinfo") == 0) {
        const char *fake = getenv("PBENCH_FAKE_CPUINFO");
        if (fake)
            return fake;
    }
    return path;
}

long sysconf(int name)
{
    static long (*real_fn)(int);
    if (!real_fn)
        real_fn = (long (*)(int))dlsym(RTLD_NEXT, "sysconf");
    if (name == _SC_NPROCESSORS_ONLN || name == _SC_NPROCESSORS_CONF) {
        long r = real_fn(name);
        return r > FAKE_N ? FAKE_N : r;
    }
    return real_fn(name);
}

int get_nprocs(void)
{
    static int (*real_fn)(void);
    if (!real_fn)
        real_fn = (int (*)(void))dlsym(RTLD_NEXT, "get_nprocs");
    int r = real_fn();
    return r > (int)FAKE_N ? (int)FAKE_N : r;
}

int get_nprocs_conf(void)
{
    static int (*real_fn)(void);
    if (!real_fn)
        real_fn = (int (*)(void))dlsym(RTLD_NEXT, "get_nprocs_conf");
    int r = real_fn();
    return r > (int)FAKE_N ? (int)FAKE_N : r;
}

int sched_getaffinity(__pid_t pid, size_t cpusetsize, cpu_set_t *mask)
{
    static int (*real_fn)(__pid_t, size_t, cpu_set_t *);
    if (!real_fn)
        real_fn = (int (*)(__pid_t, size_t, cpu_set_t *))dlsym(RTLD_NEXT, "sched_getaffinity");
    int r = real_fn(pid, cpusetsize, mask);
    if (r == 0) {
        CPU_ZERO_S(cpusetsize, mask);
        for (size_t i = 0; i < (size_t)FAKE_N && i < cpusetsize * 8; i++)
            CPU_SET_S(i, cpusetsize, mask);
    }
    return r;
}

static int open_common(const char *path, int flags, va_list ap)
{
    static int (*real_fn)(const char *, int, ...);
    if (!real_fn)
        real_fn = (int (*)(const char *, int, ...))dlsym(RTLD_NEXT, "open");
    if (flags & (O_CREAT | O_TMPFILE))
        return real_fn(redirect_cpuinfo(path), flags, va_arg(ap, int));
    return real_fn(redirect_cpuinfo(path), flags);
}

int open(const char *path, int flags, ...)
{
    va_list ap;
    va_start(ap, flags);
    int fd = open_common(path, flags, ap);
    va_end(ap);
    return fd;
}

int open64(const char *path, int flags, ...)
{
    static int (*real_fn)(const char *, int, ...);
    if (!real_fn)
        real_fn = (int (*)(const char *, int, ...))dlsym(RTLD_NEXT, "open64");
    va_list ap;
    va_start(ap, flags);
    const char *p = redirect_cpuinfo(path);
    int r = (flags & (O_CREAT | O_TMPFILE))
        ? real_fn(p, flags, va_arg(ap, int))
        : real_fn(p, flags);
    va_end(ap);
    return r;
}

int openat(int dirfd, const char *path, int flags, ...)
{
    static int (*real_fn)(int, const char *, int, ...);
    if (!real_fn)
        real_fn = (int (*)(int, const char *, int, ...))dlsym(RTLD_NEXT, "openat");
    va_list ap;
    va_start(ap, flags);
    const char *p = redirect_cpuinfo(path);
    int r = (flags & (O_CREAT | O_TMPFILE))
        ? real_fn(dirfd, p, flags, va_arg(ap, int))
        : real_fn(dirfd, p, flags);
    va_end(ap);
    return r;
}

FILE *fopen(const char *path, const char *mode)
{
    static FILE *(*real_fn)(const char *, const char *);
    if (!real_fn)
        real_fn = (FILE *(*)(const char *, const char *))dlsym(RTLD_NEXT, "fopen");
    return real_fn(redirect_cpuinfo(path), mode);
}

FILE *fopen64(const char *path, const char *mode)
{
    static FILE *(*real_fn)(const char *, const char *);
    if (!real_fn)
        real_fn = (FILE *(*)(const char *, const char *))dlsym(RTLD_NEXT, "fopen64");
    return real_fn(redirect_cpuinfo(path), mode);
}
