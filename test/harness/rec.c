/*
 * hb-rec: the recording front of every harness substitute.
 *
 * A substitute is a script whose first line is "#!<path of hb-rec>" and whose
 * second line is "#exec <interpreter> <behaviour program>". The kernel starts
 * hb-rec as  hb-rec <script path> <args...>.  hb-rec records the facts the
 * harness compares (arguments, environment, session, process group, terminal,
 * signal dispositions, signal mask, umask, open descriptors) exactly as they
 * were inherited, before any runtime changes them, into a new file in
 * <dir of script>/../records/, and then executes the behaviour program as
 *   <interpreter> -I -B <behaviour> <record path> <script path> <args...>
 *
 * It never reads stdin, so it never sees a secret. Records are line-oriented:
 * every value is hex-encoded so that arbitrary bytes survive.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/types.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

extern char **environ;

#define MAX_FD 1024

static void hex(FILE *out, const char *s, size_t n) {
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)s[i];
        fputc(digits[c >> 4], out);
        fputc(digits[c & 15], out);
    }
}

static void hexs(FILE *out, const char *s) { hex(out, s, strlen(s)); }

static const char *ftype(mode_t m) {
    if (S_ISREG(m)) return "reg";
    if (S_ISDIR(m)) return "dir";
    if (S_ISCHR(m)) return "chr";
    if (S_ISBLK(m)) return "blk";
    if (S_ISFIFO(m)) return "fifo";
    if (S_ISSOCK(m)) return "sock";
    if (S_ISLNK(m)) return "lnk";
    return "other";
}

static void die(const char *what) {
    fprintf(stderr, "hb-rec: %s: %s\n", what, strerror(errno));
    _exit(125);
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "hb-rec: no script\n");
        return 125;
    }
    const char *script = argv[1];

    /* 1. Facts that must be taken before this process opens anything. */
    struct {
        int fd, fdflags, flflags;
        struct stat st;
        char path[PATH_MAX];
    } fds[MAX_FD];
    int nfds = 0;
    for (int fd = 0; fd < MAX_FD; fd++) {
        int fdflags = fcntl(fd, F_GETFD);
        if (fdflags < 0) continue;
        fds[nfds].fd = fd;
        fds[nfds].fdflags = fdflags;
        fds[nfds].flflags = fcntl(fd, F_GETFL);
        if (fstat(fd, &fds[nfds].st) != 0) memset(&fds[nfds].st, 0, sizeof fds[nfds].st);
        fds[nfds].path[0] = 0;
#ifdef F_GETPATH
        if (fcntl(fd, F_GETPATH, fds[nfds].path) != 0) fds[nfds].path[0] = 0;
#else
        {
            char link[64];
            snprintf(link, sizeof link, "/proc/self/fd/%d", fd);
            ssize_t n = readlink(link, fds[nfds].path, sizeof fds[nfds].path - 1);
            fds[nfds].path[n > 0 ? n : 0] = 0;
        }
#endif
        nfds++;
    }

    sigset_t mask;
    sigprocmask(SIG_BLOCK, NULL, &mask);
    struct sigaction acts[NSIG];
    for (int s = 1; s < NSIG; s++) {
        if (sigaction(s, NULL, &acts[s]) != 0) acts[s].sa_handler = SIG_ERR;
    }
    mode_t um = umask(0);
    umask(um);

    pid_t pid = getpid(), ppid = getppid(), pgid = getpgrp(), sid = getsid(0);
    int has_tty = 0;
    pid_t tty_fg = -1;
    int tfd = open("/dev/tty", O_RDWR | O_NOCTTY);
    if (tfd >= 0) {
        has_tty = 1;
        tty_fg = tcgetpgrp(tfd);
        close(tfd);
    }
    char cwd[PATH_MAX];
    if (!getcwd(cwd, sizeof cwd)) cwd[0] = 0;

    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);

    /* 2. Read the script's second line: "#exec <interpreter> <behaviour>". */
    FILE *sf = fopen(script, "r");
    if (!sf) die("open script");
    char line1[PATH_MAX + 8], line2[2 * PATH_MAX + 16];
    if (!fgets(line1, sizeof line1, sf) || !fgets(line2, sizeof line2, sf)) die("read script");
    fclose(sf);
    line2[strcspn(line2, "\n")] = 0;
    if (strncmp(line2, "#exec ", 6) != 0) {
        fprintf(stderr, "hb-rec: script has no #exec line\n");
        return 125;
    }
    char *interp = line2 + 6;
    char *behaviour = strchr(interp, ' ');
    if (!behaviour) {
        fprintf(stderr, "hb-rec: #exec needs two words\n");
        return 125;
    }
    *behaviour++ = 0;

    /* 3. Write the record next to the substitutes: <bindir>/../records/. */
    char dir[PATH_MAX];
    snprintf(dir, sizeof dir, "%s", script);
    char *slash = strrchr(dir, '/');
    if (!slash) {
        fprintf(stderr, "hb-rec: script path is not absolute\n");
        return 125;
    }
    *slash = 0;
    const char *tool = slash + 1;
    char recpath[PATH_MAX];
    int rfd = -1;
    for (int seq = 0; seq < 1000 && rfd < 0; seq++) {
        int n = snprintf(recpath, sizeof recpath, "%s/../records/%ld.%09ld-%d-%d-%s.rec", dir,
                         (long)ts.tv_sec, (long)ts.tv_nsec, (int)pid, seq, tool);
        if (n < 0 || (size_t)n >= sizeof recpath) {
            fprintf(stderr, "hb-rec: record path too long\n");
            return 125;
        }
        /* Written as <name>.rec.part and renamed when complete: a recorder
         * killed half-way leaves no record that could be read as one. */
        char partpath[PATH_MAX + 8];
        snprintf(partpath, sizeof partpath, "%s.part", recpath);
        rfd = open(partpath, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        if (rfd < 0 && errno != EEXIST) die("create record");
    }
    if (rfd < 0) die("create record");
    FILE *out = fdopen(rfd, "w");
    if (!out) die("fdopen");

    fprintf(out, "tool "); hexs(out, tool); fputc('\n', out);
    fprintf(out, "script "); hexs(out, script); fputc('\n', out);
    fprintf(out, "time %ld.%09ld\n", (long)ts.tv_sec, (long)ts.tv_nsec);
    fprintf(out, "pid %d\nppid %d\npgid %d\nsid %d\n", (int)pid, (int)ppid, (int)pgid, (int)sid);
    fprintf(out, "tty %d %d\n", has_tty, (int)tty_fg);
    fprintf(out, "umask %o\n", (unsigned)um);
    fprintf(out, "cwd "); hexs(out, cwd); fputc('\n', out);
    for (int i = 2; i < argc; i++) {
        fprintf(out, "arg "); hexs(out, argv[i]); fputc('\n', out);
    }
    for (char **e = environ; *e; e++) {
        fprintf(out, "env "); hexs(out, *e); fputc('\n', out);
    }
    for (int s = 1; s < NSIG; s++) {
        const char *d = acts[s].sa_handler == SIG_DFL   ? "dfl"
                        : acts[s].sa_handler == SIG_IGN ? "ign"
                        : acts[s].sa_handler == SIG_ERR ? "err"
                                                        : "handler";
        fprintf(out, "sig %d %s %d\n", s, d, sigismember(&mask, s) == 1);
    }
    for (int i = 0; i < nfds; i++) {
        fprintf(out, "fd %d %d %d %s %llu %llu ", fds[i].fd, fds[i].fdflags & FD_CLOEXEC,
                fds[i].flflags & O_ACCMODE, ftype(fds[i].st.st_mode),
                (unsigned long long)fds[i].st.st_dev, (unsigned long long)fds[i].st.st_ino);
        hexs(out, fds[i].path);
        fputc('\n', out);
    }
#ifdef __linux__
    {
        /* The kernel's own view, as a cross-check of the sigaction() lines. */
        FILE *st = fopen("/proc/self/status", "r");
        char l[256];
        while (st && fgets(l, sizeof l, st)) {
            if (!strncmp(l, "SigBlk:", 7) || !strncmp(l, "SigIgn:", 7) || !strncmp(l, "SigCgt:", 7)) {
                l[strcspn(l, "\n")] = 0;
                fprintf(out, "procsig %s\n", l);
            }
        }
        if (st) fclose(st);
    }
#endif
    fprintf(out, "end\n");
    if (fflush(out) != 0 || fsync(rfd) != 0) die("write record");
    if (fclose(out) != 0) die("close record");
    {
        char partpath[PATH_MAX + 8];
        snprintf(partpath, sizeof partpath, "%s.part", recpath);
        if (rename(partpath, recpath) != 0) die("publish record");
    }

    /* 4. Hand over to the behaviour program; everything inherited stays as it was. */
    char **nargv = calloc((size_t)argc + 6, sizeof *nargv);
    if (!nargv) die("calloc");
    int k = 0;
    nargv[k++] = interp;
    nargv[k++] = "-I";
    nargv[k++] = "-B";
    nargv[k++] = behaviour;
    nargv[k++] = recpath;
    nargv[k++] = (char *)script;
    for (int i = 2; i < argc; i++) nargv[k++] = argv[i];
    nargv[k] = NULL;
    execv(interp, nargv);
    die("exec behaviour");
    return 125;
}
