/* hb-envexec: start a program with an environment given entry by entry,
 * verbatim, entries without '=' included (the process library cannot pass one).
 *
 *   hb-envexec [-e ENTRY]... -- PATH ARGV0 [ARG...]
 *
 * The harness builds the entries from the run's checked environment (SAFE-4)
 * plus the raw extras a scenario names; this program only executes PATH. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    char **envp = calloc((size_t)argc + 1, sizeof *envp);
    if (!envp) return 125;
    int n = 0, i = 1;
    for (; i < argc; i++) {
        if (strcmp(argv[i], "--") == 0) { i++; break; }
        if (strcmp(argv[i], "-e") == 0 && i + 1 < argc) { envp[n++] = argv[++i]; continue; }
        fprintf(stderr, "hb-envexec: unexpected argument\n");
        return 125;
    }
    if (i + 1 >= argc) {
        fprintf(stderr, "hb-envexec: no program\n");
        return 125;
    }
    envp[n] = NULL;
    execve(argv[i], &argv[i + 1], envp);
    perror("hb-envexec: execve");
    return 127;
}
