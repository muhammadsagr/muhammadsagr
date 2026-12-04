#pragma once

#include <cstddef>
#include <cstdio>
#include <string>
#include <vector>

namespace mp {

// A child process with one pipe: we either read its stdout or write its stdin.
// Arguments are passed as a vector (no shell on POSIX), so file names with
// spaces or quotes are safe. stderr is inherited from the host.
class Subprocess {
public:
    enum class Direction { ReadFromChild, WriteToChild };

    Subprocess(const std::vector<std::string>& argv, Direction direction);
    ~Subprocess();

    Subprocess(const Subprocess&) = delete;
    Subprocess& operator=(const Subprocess&) = delete;

    bool readExact(void* buffer, std::size_t bytes);      // false on EOF or short read
    bool writeAll(const void* buffer, std::size_t bytes); // false if the child went away
    std::string readAll();

    void terminate();   // stop the child immediately (used on cancel)
    int finish();       // close the pipe, wait, return the exit code (-1 if killed)

private:
    std::FILE* stream_ = nullptr;
    long pid_ = -1;
    bool finished_ = false;
    int exitCode_ = -1;
};

} // namespace mp
