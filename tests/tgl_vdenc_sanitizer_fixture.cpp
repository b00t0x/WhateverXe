#include <cstdlib>
#include <cstdio>
#include <dlfcn.h>

extern "C" void *fixtureSanitizedAlloc(size_t size) { return std::calloc(1, size); }
extern "C" void fixtureSanitizedFree(void *memory) { std::free(memory); }

int main(int argc, char **argv) {
    if (argc < 4)
        return 1;
    // Run Python after dyld has initialized the sanitizer runtimes.
    void *python = dlopen(argv[1], RTLD_NOW | RTLD_GLOBAL);
    if (!python) {
        std::fprintf(stderr, "%s\n", dlerror());
        return 1;
    }
    using PythonMain = int (*)(int, char **);
    auto pythonMain = reinterpret_cast<PythonMain>(dlsym(python, "Py_BytesMain"));
    if (!pythonMain) {
        std::fprintf(stderr, "%s\n", dlerror());
        return 1;
    }
    return pythonMain(argc - 2, argv + 2);
}
