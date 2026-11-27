/* ScriptKitty's own launcher on a Mac (exam 21 Nov, finding 13; row x13).
 *
 * Full Disk Access is given to this small program, not to the Python it starts. It does one thing: start ScriptKitty's
 * service, `python3 -E -s -u mac.py serve`, with a fixed environment, pass on launchd's stop signals, and end when the
 * service ends. The service gets the grant because macOS counts the program launchd started, this one, as responsible
 * for the processes it starts. The shipped Python started any other way holds no grant of its own.
 *
 * It refuses to run unless it is root and launchd (pid 1) is its parent: a program running as the person cannot borrow
 * the grant through it. It takes no arguments and reads no environment, so nothing can change what it runs; it is signed
 * with the hardened runtime, so DYLD_* variables cannot load code into it. Built on a Mac by build.sh (clang, both
 * processors, ad-hoc signed: a Developer ID is a purchase, row m4). On Linux it builds for tests/mac/check-mac-launcher.sh
 * with -DSK_LIB=<a test folder>.
 */
#include <errno.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef SK_LIB
#define SK_LIB "/Library/Application Support/ScriptKitty"
#endif

static volatile pid_t child = 0;

static void pass_on(int sig) {
    if (child > 0) kill(child, sig);
}

int main(void) {
    if (getuid() != 0 || geteuid() != 0 || getppid() != 1) {
        fprintf(stderr, "ScriptKitty: this program only starts ScriptKitty's service, as root, from launchd. "
                        "To restart the service: sudo sk restart\n");
        return 64;
    }
    char *const argv[] = {SK_LIB "/python/bin/python3", "-E", "-s", "-u", SK_LIB "/mac.py", "serve", NULL};
    char *const envp[] = {"PATH=/usr/bin:/bin:/usr/sbin:/sbin", "LANG=en_US.UTF-8", NULL};

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = pass_on;
    sa.sa_flags = SA_RESTART;
    sigemptyset(&sa.sa_mask);
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGHUP, &sa, NULL);
    sigaction(SIGQUIT, &sa, NULL);

    pid_t pid;
    int rc = posix_spawn(&pid, argv[0], NULL, NULL, argv, envp);
    if (rc != 0) {
        fprintf(stderr, "ScriptKitty: could not start %s: %s\n", argv[0], strerror(rc));
        return 1;
    }
    child = pid;
    int st;
    for (;;) {
        pid_t w = waitpid(pid, &st, 0);
        if (w == pid) break;
        if (w < 0 && errno != EINTR) {
            fprintf(stderr, "ScriptKitty: lost the service: %s\n", strerror(errno));
            return 1;
        }
    }
    if (WIFEXITED(st)) return WEXITSTATUS(st);
    if (WIFSIGNALED(st)) return 128 + WTERMSIG(st);
    return 1;
}
