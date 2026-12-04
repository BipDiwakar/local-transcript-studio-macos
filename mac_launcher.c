#include <limits.h>
#include <mach-o/dyld.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    char executable[PATH_MAX];
    char resolved[PATH_MAX];
    char script[PATH_MAX];
    uint32_t size = sizeof(executable);

    if (_NSGetExecutablePath(executable, &size) != 0 || !realpath(executable, resolved)) {
        fputs("Could not locate the Studio executable.\n", stderr);
        return 1;
    }

    char *marker = strstr(resolved, "/Contents/MacOS/");
    if (!marker) {
        fputs("Open the Studio app bundle, not its executable on its own.\n", stderr);
        return 1;
    }
    *marker = '\0';
    int count = snprintf(script, sizeof(script), "%s/Contents/Resources/launch_app.command", resolved);
    if (count < 0 || (size_t)count >= sizeof(script)) {
        fputs("The Studio app path is too long.\n", stderr);
        return 1;
    }

    char **args = calloc((size_t)argc + 2, sizeof(*args));
    if (!args)
        return 1;
    args[0] = "/bin/zsh";
    args[1] = script;
    for (int i = 1; i < argc; ++i)
        args[i + 1] = argv[i];

    execv(args[0], args);
    perror("Could not start Studio");
    free(args);
    return 1;
}
