/* LD_PRELOAD shim: let Source keep booting when its UDP port scan fails.
 *
 * Portal 2's engine binds several UDP sockets at startup by scanning a
 * 10-port window from a fixed base (server 27015+, client 27005+, LAN/TV
 * 27020+, and other LAN discovery ranges). When a window is exhausted the engine
 * dereferences a NULL socket and segfaults in client.so, capping this host
 * at 5 concurrent instances (10 ports / 2 per instance) without -port, or
 * 10 with it. This shim retries a failed AF_INET bind on an OS-assigned
 * ephemeral port, which is safe here: the benchmark drives the game over
 * the TCP netconsole and X11, never over LAN discovery sockets.
 */

#define _GNU_SOURCE

#include <dlfcn.h>
#include <errno.h>
#include <netinet/in.h>
#include <string.h>
#include <sys/socket.h>

typedef int (*bind_fn)(int, const struct sockaddr *, socklen_t);

static bind_fn real_bind;

__attribute__((constructor))
static void portshim_init(void)
{
    real_bind = (bind_fn)dlsym(RTLD_NEXT, "bind");
}

int bind(int fd, const struct sockaddr *addr, socklen_t len)
{
    if (!real_bind)
        portshim_init();

    int rc = real_bind(fd, addr, len);
    if (rc != -1 || errno != EADDRINUSE || !addr ||
        addr->sa_family != AF_INET || len < sizeof(struct sockaddr_in))
        return rc;

    /* The requesting port is taken; fall back to an ephemeral port so the
     * engine sees a working socket instead of crashing after 10 failures. */
    struct sockaddr_in any;
    memcpy(&any, addr, sizeof(any));
    any.sin_port = 0;
    return real_bind(fd, (const struct sockaddr *)&any, sizeof(any));
}
