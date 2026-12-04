#include "subprocess.hpp"

#include <cerrno>

#include "error.hpp"

#ifdef _WIN32
#  include <stdio.h>
#else
#  include <csignal>
#  include <fcntl.h>
#  include <mutex>
#  include <spawn.h>
#  include <sys/wait.h>
#  include <unistd.h>
extern char** environ;
#endif

namespace mp {

#ifdef _WIN32

// Windows: _popen goes through cmd.exe, so every argument is double-quoted.
static std::string quoteArg(const std::string& arg)
{
    std::string out = "\"";
    for (char c : arg) {
        if (c == '"') out += '\\';
        out += c;
    }
    return out + "\"";
}

Subprocess::Subprocess(const std::vector<std::string>& argv, Direction direction)
{
    std::string cmd = "\"";   // cmd.exe strips one outer pair of quotes
    for (std::size_t i = 0; i < argv.size(); ++i) cmd += (i ? " " : "") + quoteArg(argv[i]);
    cmd += "\"";
    stream_ = _popen(cmd.c_str(), direction == Direction::ReadFromChild ? "rb" : "wb");
    if (!stream_) throw Error(MP_ERR_PROCESS, "could not start '" + argv[0] + "'");
}

void Subprocess::terminate() {}

int Subprocess::finish()
{
    if (!finished_) {
        finished_ = true;
        exitCode_ = _pclose(stream_);
        stream_ = nullptr;
    }
    return exitCode_;
}

#else

static void makePipe(int fds[2])
{
#ifdef __linux__
    if (pipe2(fds, O_CLOEXEC) != 0) throw Error(MP_ERR_PROCESS, "pipe() failed");
#else
    if (pipe(fds) != 0) throw Error(MP_ERR_PROCESS, "pipe() failed");
    fcntl(fds[0], F_SETFD, FD_CLOEXEC);
    fcntl(fds[1], F_SETFD, FD_CLOEXEC);
#endif
}

Subprocess::Subprocess(const std::vector<std::string>& argv, Direction direction)
{
    // A write to an encoder that has exited must fail with EPIPE instead of
    // killing the whole host process (the .NET runtime already does this).
    static std::once_flag sigpipeOnce;
    std::call_once(sigpipeOnce, [] { std::signal(SIGPIPE, SIG_IGN); });

    int fds[2];
    makePipe(fds); // close-on-exec, so concurrent children never inherit them
    const bool reading = direction == Direction::ReadFromChild;
    const int childEnd = reading ? fds[1] : fds[0];
    const int parentEnd = reading ? fds[0] : fds[1];

    posix_spawn_file_actions_t actions;
    posix_spawn_file_actions_init(&actions);
    posix_spawn_file_actions_adddup2(&actions, childEnd, reading ? STDOUT_FILENO : STDIN_FILENO);

    std::vector<char*> args;
    for (const auto& a : argv) args.push_back(const_cast<char*>(a.c_str()));
    args.push_back(nullptr);

    // Own process group: Ctrl+C in the terminal reaches only the host app,
    // which then cancels cleanly instead of ffmpeg dying underneath it.
    posix_spawnattr_t attrs;
    posix_spawnattr_init(&attrs);
    posix_spawnattr_setflags(&attrs, POSIX_SPAWN_SETPGROUP);
    posix_spawnattr_setpgroup(&attrs, 0);

    pid_t pid = -1;
    const int rc = posix_spawnp(&pid, args[0], &actions, &attrs, args.data(), environ);
    posix_spawnattr_destroy(&attrs);
    posix_spawn_file_actions_destroy(&actions);
    close(childEnd);
    if (rc != 0) {
        close(parentEnd);
        throw Error(MP_ERR_PROCESS, "could not start '" + argv[0] + "' - is it installed and on PATH?");
    }
    pid_ = pid;
    stream_ = fdopen(parentEnd, reading ? "rb" : "wb");
    if (!stream_) {
        close(parentEnd);
        terminate();
        finish();
        throw Error(MP_ERR_PROCESS, "fdopen() failed");
    }
}

void Subprocess::terminate()
{
    if (!finished_ && pid_ > 0) kill(static_cast<pid_t>(pid_), SIGKILL);
}

int Subprocess::finish()
{
    if (finished_) return exitCode_;
    finished_ = true;
    if (stream_) {
        std::fclose(stream_);
        stream_ = nullptr;
    }
    int status = 0;
    pid_t r;
    do {
        r = waitpid(static_cast<pid_t>(pid_), &status, 0);
    } while (r < 0 && errno == EINTR);
    exitCode_ = (r > 0 && WIFEXITED(status)) ? WEXITSTATUS(status) : -1;
    return exitCode_;
}

#endif

Subprocess::~Subprocess()
{
    finish();
}

bool Subprocess::readExact(void* buffer, std::size_t bytes)
{
    return stream_ && std::fread(buffer, 1, bytes, stream_) == bytes;
}

bool Subprocess::writeAll(const void* buffer, std::size_t bytes)
{
    return stream_ && std::fwrite(buffer, 1, bytes, stream_) == bytes;
}

std::string Subprocess::readAll()
{
    std::string out;
    char buf[4096];
    std::size_t n;
    while (stream_ && (n = std::fread(buf, 1, sizeof buf, stream_)) > 0) out.append(buf, n);
    return out;
}

} // namespace mp
