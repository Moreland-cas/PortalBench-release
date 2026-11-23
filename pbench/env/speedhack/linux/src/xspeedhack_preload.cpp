#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#include <atomic>

namespace {

struct TimeState {
  uint64_t base_real_ns;
  uint64_t base_virtual_ns;
  uint64_t clock_start_sec;
  double speed;
};

pthread_mutex_t g_state_mutex = PTHREAD_MUTEX_INITIALIZER;
pthread_once_t g_init_once = PTHREAD_ONCE_INIT;

TimeState g_state = {};
std::atomic<bool> g_shutdown{false};

char g_socket_path[sizeof(sockaddr_un::sun_path)] = {};
int g_server_fd = -1;

uint64_t read_monotonic_ns() {
  timespec ts {};
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return static_cast<uint64_t>(ts.tv_sec) * 1000000000ULL +
         static_cast<uint64_t>(ts.tv_nsec);
}

void build_socket_path() {
  const char* configured_path = getenv("XSH_SOCKET");
  if ((configured_path == nullptr || configured_path[0] == '\0')) {
    configured_path = getenv("XSPEEDHACK_SOCKET_PATH");
  }
  if (configured_path != nullptr && configured_path[0] != '\0' &&
      strlen(configured_path) < sizeof(g_socket_path)) {
    snprintf(g_socket_path, sizeof(g_socket_path), "%s", configured_path);
    return;
  }

  snprintf(g_socket_path,
           sizeof(g_socket_path),
           "/tmp/xspeedhack-%ld.sock",
           static_cast<long>(getpid()));
}

void initialize_time_state() {
  timeval wall_time {};
  gettimeofday(&wall_time, nullptr);

  g_state.base_real_ns = read_monotonic_ns();
  g_state.base_virtual_ns =
      static_cast<uint64_t>(wall_time.tv_usec) * 1000ULL;
  g_state.clock_start_sec = static_cast<uint64_t>(wall_time.tv_sec);
  g_state.speed = 1.0;
}

uint64_t current_virtual_ns_locked(uint64_t real_now_ns) {
  const uint64_t elapsed_real_ns = real_now_ns - g_state.base_real_ns;
  const long double scaled_ns =
      static_cast<long double>(elapsed_real_ns) * g_state.speed;
  return g_state.base_virtual_ns + static_cast<uint64_t>(scaled_ns);
}

void snapshot_state(double* out_speed, uint64_t* out_virtual_ns) {
  pthread_mutex_lock(&g_state_mutex);
  const uint64_t virtual_now_ns = current_virtual_ns_locked(read_monotonic_ns());
  *out_speed = g_state.speed;
  *out_virtual_ns = virtual_now_ns;
  pthread_mutex_unlock(&g_state_mutex);
}

void set_speed(double new_speed) {
  if (new_speed < 0.0) {
    return;
  }

  pthread_mutex_lock(&g_state_mutex);

  const uint64_t real_now_ns = read_monotonic_ns();
  const uint64_t virtual_now_ns = current_virtual_ns_locked(real_now_ns);

  g_state.base_real_ns = real_now_ns;
  g_state.base_virtual_ns = virtual_now_ns;
  g_state.speed = new_speed;

  pthread_mutex_unlock(&g_state_mutex);
}

void write_all(int fd, const char* buffer, size_t length) {
  size_t offset = 0;
  while (offset < length) {
    const ssize_t written = write(fd, buffer + offset, length - offset);
    if (written <= 0) {
      return;
    }
    offset += static_cast<size_t>(written);
  }
}

void trim_line(char* line) {
  size_t length = strlen(line);
  while (length > 0 &&
         (line[length - 1] == '\n' || line[length - 1] == '\r' ||
          line[length - 1] == ' ' || line[length - 1] == '\t')) {
    line[length - 1] = '\0';
    --length;
  }

  size_t start = 0;
  while (line[start] == ' ' || line[start] == '\t') {
    ++start;
  }

  if (start > 0) {
    memmove(line, line + start, strlen(line + start) + 1);
  }
}

void build_status_reply(char* response, size_t response_size) {
  double speed = 0.0;
  uint64_t virtual_ns = 0;
  snapshot_state(&speed, &virtual_ns);

  snprintf(response,
           response_size,
           "ok speed=%.6f virtual_ns=%llu\n",
           speed,
           static_cast<unsigned long long>(virtual_ns));
}

void handle_command(const char* command, char* response, size_t response_size) {
  if (strcmp(command, "pause") == 0) {
    set_speed(0.0);
    snprintf(response, response_size, "ok speed=0.000000\n");
    return;
  }

  if (strcmp(command, "resume") == 0) {
    set_speed(1.0);
    snprintf(response, response_size, "ok speed=1.000000\n");
    return;
  }

  if (strcmp(command, "status") == 0) {
    build_status_reply(response, response_size);
    return;
  }

  if (strncmp(command, "speed ", 6) == 0) {
    char* end = nullptr;
    errno = 0;
    const double speed = strtod(command + 6, &end);
    while (end != nullptr && (*end == ' ' || *end == '\t')) {
      ++end;
    }

    if (errno != 0 || end == command + 6 ||
        (end != nullptr && *end != '\0') || speed < 0.0) {
      snprintf(response, response_size, "error invalid speed\n");
      return;
    }

    set_speed(speed);
    snprintf(response, response_size, "ok speed=%.6f\n", speed);
    return;
  }

  snprintf(response, response_size, "error unknown command\n");
}

void serve_client(int client_fd) {
  char command[256] = {};
  size_t offset = 0;

  while (offset + 1 < sizeof(command)) {
    const ssize_t received =
        read(client_fd, command + offset, sizeof(command) - offset - 1);
    if (received < 0) {
      if (errno == EINTR) {
        continue;
      }
      close(client_fd);
      return;
    }

    if (received == 0) {
      break;
    }

    offset += static_cast<size_t>(received);
    if (memchr(command, '\n', offset) != nullptr) {
      break;
    }
  }

  command[offset] = '\0';
  trim_line(command);

  char response[256] = {};
  handle_command(command, response, sizeof(response));
  write_all(client_fd, response, strlen(response));
  close(client_fd);
}

void* control_thread_main(void*) {
  unlink(g_socket_path);

  const int server_fd = socket(AF_UNIX, SOCK_STREAM, 0);
  if (server_fd < 0) {
    return nullptr;
  }

  sockaddr_un address {};
  address.sun_family = AF_UNIX;
  snprintf(address.sun_path, sizeof(address.sun_path), "%s", g_socket_path);

  if (bind(server_fd, reinterpret_cast<sockaddr*>(&address), sizeof(address)) !=
      0) {
    close(server_fd);
    return nullptr;
  }

  if (listen(server_fd, 4) != 0) {
    close(server_fd);
    unlink(g_socket_path);
    return nullptr;
  }

  g_server_fd = server_fd;

  while (!g_shutdown.load()) {
    const int client_fd = accept(server_fd, nullptr, nullptr);
    if (client_fd < 0) {
      if (errno == EINTR) {
        continue;
      }
      break;
    }

    serve_client(client_fd);
  }

  close(server_fd);
  g_server_fd = -1;
  unlink(g_socket_path);
  return nullptr;
}

void initialize_once() {
  build_socket_path();
  initialize_time_state();

  pthread_t control_thread = {};
  if (pthread_create(&control_thread, nullptr, control_thread_main, nullptr) ==
      0) {
    pthread_detach(control_thread);
  }
}

void ensure_initialized() {
  pthread_once(&g_init_once, initialize_once);
}

}  // namespace

extern "C" double Plat_FloatTime() {
  ensure_initialized();

  double speed = 0.0;
  uint64_t virtual_ns = 0;
  snapshot_state(&speed, &virtual_ns);
  (void)speed;
  return static_cast<double>(virtual_ns) / 1000000000.0;
}

extern "C" unsigned int Plat_MSTime() {
  ensure_initialized();

  double speed = 0.0;
  uint64_t virtual_ns = 0;
  snapshot_state(&speed, &virtual_ns);
  (void)speed;
  return static_cast<unsigned int>(virtual_ns / 1000000ULL);
}

extern "C" long long Plat_GetClockStart() {
  ensure_initialized();

  pthread_mutex_lock(&g_state_mutex);
  const uint64_t clock_start_sec = g_state.clock_start_sec;
  pthread_mutex_unlock(&g_state_mutex);

  return static_cast<long long>(clock_start_sec);
}

__attribute__((constructor)) static void xspeedhack_init() {
  ensure_initialized();
}

__attribute__((destructor)) static void xspeedhack_shutdown() {
  g_shutdown.store(true);

  if (g_server_fd >= 0) {
    close(g_server_fd);
    g_server_fd = -1;
  }

  if (g_socket_path[0] != '\0') {
    unlink(g_socket_path);
  }
}
