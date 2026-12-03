/*
 * "Launch this": the SprintForge setup launcher (double-click on the Ubuntu desktop).
 *
 * The stick is exFAT, so the desktop mounts every file executable and GNOME Files runs a native
 * program on double-click (scripts only open in the text editor). This program finds the folder it
 * lives in, then opens a terminal window that runs setup.sh from that folder, so the person at the
 * box can read the plan and answer its questions. The window stays open at the end.
 *
 * Without a desktop (SSH, a text console) it runs setup.sh in the current terminal instead. The inner shell ends
 * with exit "$status", so in that in-place mode this program exits with setup.sh's own code (0 complete, 3 a restart
 * is needed, 4 cancelled at the plan, 5 waiting on the box owner, 6 the self-test failed, 7 setup is already running
 * in another window, 1 or more any other failure). When it opens a terminal window it
 * returns 0 as soon as the window is up; the window itself closes with setup's code.
 *
 * Built with -DSF_COLLECT it is "Save logs to USB" (contract 10f): the same terminal logic, but it runs
 * setup.sh --collect, which saves a diagnostic bundle to reports/diag on the stick for the laptop.
 *
 * Before it spawns anything (and before it execs in place) it chdir()s to $HOME, or to / when HOME is unset or
 * unusable, so no terminal or shell started from here keeps the stick busy and Eject works (contract 10g).
 *
 * Build (static, so it runs on any x86_64 Ubuntu); the output names carry the spaces:
 *   gcc -O2 -static -o "Launch this" sprintforge-setup.c
 *   gcc -O2 -static -DSF_COLLECT -o "Save logs to USB" sprintforge-setup.c
 */
#define _GNU_SOURCE
#include <errno.h>
#include <limits.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;

#ifdef SF_COLLECT
#define SF_TITLE "SprintForge Collect"
#define SF_SETUP_ARGS "--collect --from-launcher"
/* the shell lines that report the end, by setup.sh's exit status (collect: 0 on the stick, 5 box only) */
#define SF_END_LINES \
    "if [ $status -eq 0 ]; then echo \"SprintForge Collect finished: the bundle is in reports/diag on the stick.\"; " \
    "elif [ $status -eq 5 ]; then echo \"The bundle is saved on the box (~/sprintforge/diag/pending), not on the stick. Plug the stick in and run Save logs to USB again.\"; " \
    "else echo \"SprintForge Collect stopped (code $status). See the lines above.\"; fi; "
#else
#define SF_TITLE "SprintForge Setup"
#define SF_SETUP_ARGS "--from-launcher"
/* the shell lines that report the end, by setup.sh's exit status (contract 10g): 0 complete, 3 a restart is needed
   (run resume afterwards), 4 cancelled at the plan (nothing was changed: not a failure), 5 pending, 6 the self-test
   failed (SprintForge is installed and the team can still start it, council 2026-10-19), 7 already running in
   another window (nothing was touched), anything else a failure. On a failure the report may have stayed on the
   box (a read-only stick), so the lines point at what setup printed instead of claiming the stick holds it. */
#define SF_END_LINES \
    "if [ $status -eq 0 ]; then echo \"SprintForge is installed, tested and running.\"; " \
    "elif [ $status -eq 3 ]; then echo \"A restart is needed (the window says why). Restart the box from the desktop power menu, log in as the team, and run: ~/sprintforge/tools/sfsetup resume\"; " \
    "elif [ $status -eq 4 ]; then echo \"Setup was cancelled. Nothing was changed on this box.\"; " \
    "elif [ $status -eq 5 ]; then echo \"Waiting on the box owner (see the list above).\"; " \
    "elif [ $status -eq 6 ]; then echo \"The self-test failed, but SprintForge is installed. To run it anyway: ~/sprintforge/bin/sfctl start --kiosk\"; " \
    "echo \"Setup printed where the report is saved, just above.\"; " \
    "elif [ $status -eq 7 ]; then echo \"Setup is already running in another window.\"; " \
    "else echo \"Setup stopped (code $status). Setup printed where the report is saved, just above. Eject the stick and bring it back to Pat's laptop.\"; fi; "
#endif

static int on_path(const char *name) {
    const char *path = getenv("PATH");
    char buf[PATH_MAX];
    if (!path) path = "/usr/local/bin:/usr/bin:/bin";
    const char *p = path;
    while (*p) {
        const char *colon = strchr(p, ':');
        size_t len = colon ? (size_t)(colon - p) : strlen(p);
        if (len > 0 && len + strlen(name) + 2 < sizeof(buf)) {
            memcpy(buf, p, len);
            buf[len] = '/';
            strcpy(buf + len + 1, name);
            if (access(buf, X_OK) == 0) return 1;
        }
        if (!colon) break;
        p = colon + 1;
    }
    return 0;
}

/* Start a terminal; success when it is still running after a moment or exited cleanly
   (gnome-terminal and ptyxis hand the window to a server process and exit 0). */
static int try_terminal(char *const argv[]) {
    pid_t pid;
    if (!on_path(argv[0])) return 0;
    if (posix_spawnp(&pid, argv[0], NULL, NULL, argv, environ) != 0) return 0;
    for (int i = 0; i < 30; i++) {           /* about 1.5 s */
        int status;
        pid_t r = waitpid(pid, &status, WNOHANG);
        if (r == pid) return WIFEXITED(status) && WEXITSTATUS(status) == 0;
        if (r < 0) return 0;
        struct timespec ts = {0, 50 * 1000 * 1000};
        nanosleep(&ts, NULL);
    }
    return 1;                                 /* still running: the window is up */
}

static void notify(const char *title, const char *text) {
    char *zen[] = {"zenity", "--error", "--no-wrap", "--title", (char *)title, "--text", (char *)text, NULL};
    char *ntf[] = {"notify-send", (char *)title, (char *)text, NULL};
    pid_t pid;
    if (on_path("zenity") && posix_spawnp(&pid, "zenity", NULL, NULL, zen, environ) == 0) { waitpid(pid, NULL, 0); return; }
    if (on_path("notify-send") && posix_spawnp(&pid, "notify-send", NULL, NULL, ntf, environ) == 0) { waitpid(pid, NULL, 0); return; }
    fprintf(stderr, "%s: %s\n", title, text);
}

/* Leave the stick: a process whose working directory is on it keeps it busy and Eject refuses. */
static void leave_stick(void) {
    const char *home = getenv("HOME");
    if (home && home[0] && chdir(home) == 0) return;
    if (chdir("/") != 0) perror("chdir");     /* nothing more to try; carry on, every path below is absolute */
}

int main(int argc, char **argv) {
    (void)argc; (void)argv;
    leave_stick();                            /* before any terminal is spawned and before the exec-in-place path */
    char self[PATH_MAX];
    ssize_t n = readlink("/proc/self/exe", self, sizeof(self) - 1);
    if (n <= 0) { notify(SF_TITLE, "Could not find where this program lives."); return 1; }
    self[n] = '\0';
    char *slash = strrchr(self, '/');
    if (slash) *slash = '\0';

    char script[PATH_MAX + 32];
    snprintf(script, sizeof(script), "%s/setup.sh", self);
    if (access(script, R_OK) != 0) {
        notify(SF_TITLE, "setup.sh is missing next to this program. Is this the SPRINTFORGE stick?");
        return 1;
    }
    if (strchr(script, '\'')) { notify(SF_TITLE, "The stick's folder name contains a quote; rename it and try again."); return 1; }

    char inner[PATH_MAX * 2 + 1024];
    /* setup writes "1" to SF_LAUNCHER_WAITED_FILE when its setup page already waited for Enter or Close,
       so the window is not asked to close twice. */
    snprintf(inner, sizeof(inner),
             "printf '\\033]0;" SF_TITLE "\\007'; "
             "SF_LAUNCHER_WAITED_FILE=$(mktemp 2>/dev/null || echo /tmp/sf-launcher-$$); export SF_LAUNCHER_WAITED_FILE; "
             ": > \"$SF_LAUNCHER_WAITED_FILE\"; "
             "bash '%s' " SF_SETUP_ARGS "; status=$?; echo; "
             SF_END_LINES
             "if [ ! -s \"$SF_LAUNCHER_WAITED_FILE\" ]; then read -r -p 'Press Enter to close this window. ' _; "
             "else sleep 2; fi; rm -f \"$SF_LAUNCHER_WAITED_FILE\"; "
             "exit \"$status\"",
             script);

    int graphical = getenv("DISPLAY") || getenv("WAYLAND_DISPLAY");
    if (!graphical || isatty(STDIN_FILENO)) {
        char *argv_bash[] = {"bash", "-c", inner, NULL};
        execvp("bash", argv_bash);
        perror("bash");
        return 1;
    }

    char *ptyxis[]  = {"ptyxis", "--new-window", "--", "bash", "-c", inner, NULL};
    char *gnome[]   = {"gnome-terminal", "--wait", "--title=" SF_TITLE, "--", "bash", "-c", inner, NULL};
    char *kgx[]     = {"kgx", "--", "bash", "-c", inner, NULL};
    char *konsole[] = {"konsole", "-e", "bash", "-c", inner, NULL};
    char *xfce[]    = {"xfce4-terminal", "-x", "bash", "-c", inner, NULL};
    char *xte[]     = {"x-terminal-emulator", "-e", "bash", "-c", inner, NULL};
    char *xterm[]   = {"xterm", "-T", SF_TITLE, "-e", "bash", "-c", inner, NULL};
    char **terms[] = {ptyxis, gnome, kgx, konsole, xfce, xte, xterm};
    for (size_t i = 0; i < sizeof(terms) / sizeof(terms[0]); i++)
        if (try_terminal(terms[i])) return 0;

#ifdef SF_COLLECT
    notify(SF_TITLE,
           "No terminal program was found. Open the stick in Files, right-click, choose Open in Terminal, and type: bash setup.sh --collect");
#else
    notify(SF_TITLE,
           "No terminal program was found. Open the stick in Files, right-click, choose Open in Terminal, and type: bash setup.sh");
#endif
    return 1;
}
