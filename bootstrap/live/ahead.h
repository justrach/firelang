// A prediction is an untrusted guess about object bytes. It is made in a
// short-lived fork after type checking, before connecting the proof worker.
// Only the original process can send proof records or an actual object.
#include <poll.h>
static struct Preview {
    FILE *object;
    int pipe[2];
    pid_t owner, child;
} preview;

static void preview_prepare(void) {
    if (!(preview.object = tmpfile())) return;
    if (fileno(preview.object) <= 4 || pipe(preview.pipe)) {
        fclose(preview.object);
        preview.object = NULL;
    }
}

static void preview_drop(void) {
    if (!preview.object) return;
    close(preview.pipe[1]);
    fclose(preview.object);
    preview.object = NULL;
}

// The controlling process can prefer an already finished real compilation.
// A slow or failed prediction is never a reason to wait for a writer.
static int preview_send(int actual) {
    close(preview.pipe[1]);
    struct pollfd fds[] = {{actual, POLLIN, 0}, {preview.pipe[0], POLLIN, 0}};
    int sent = 1;
    char mark;
    if (poll(fds, 2, -1) > 0 && !fds[0].revents && (fds[1].revents & POLLIN) &&
        read(preview.pipe[0], &mark, 1) == 1 && mark == 'P')
        sent = send_object(preview.object, 3);
    close(preview.pipe[0]);
    fclose(preview.object);
    preview.object = NULL;
    return sent;
}

// A normal compiler exit (including a proof diagnostic) reaps the
// predictor. A worker inherits the handler but never owns this child.
// The independent alarm bounds abandoned predictions after abrupt exits.
static void preview_reap(void) {
    if (preview.child <= 0 || getpid() != preview.owner) return;
    pid_t pid;
    do { pid = waitpid(preview.child, NULL, WNOHANG); } while (pid < 0 && errno == EINTR);
    if (pid != 0) return;
    kill(preview.child, SIGKILL);
    while (waitpid(preview.child, NULL, 0) < 0 && errno == EINTR) {}
}

uint64_t fire_ahead_start(uint64_t *arena) {
    if (!preview.object) return 0;
    preview.owner = getpid();
    if (atexit(preview_reap)) {
        preview_drop();
        return 0;
    }
    preview.child = fork();
    if (preview.child) {
        // Includes fork failure. Do not carry the extra pipe into the
        // real solver or any of its descendants.
        preview_drop();
        return 0;
    }
    // The compiler branch has already closed live_notify, the actual
    // object descriptor and the controller input. Drop the solver socket,
    // helper channel and diagnostics before invoking the native emitter.
    sigset_t set;
    if (signal(SIGALRM, SIG_DFL) == SIG_ERR || sigemptyset(&set) ||
        sigaddset(&set, SIGALRM) || sigprocmask(SIG_UNBLOCK, &set, NULL)) _exit(1);
    alarm(1);
    solver_detach();
    close(0);
    close(2);
    if (dup2(fileno(preview.object), 1) < 0) _exit(1);
    for (size_t i = 0; i < shared_count; ++i)
        if (mprotect(shared_regions[i].base, shared_regions[i].size, PROT_NONE)) _exit(1);
    arena[8] = 0; // no function or proof cache protocol in this fork
    return 1;
}

uint64_t fire_ahead_finish(void) {
    close(1);
    // A closed pipe means the controller no longer needs the guess.
    _exit(send_all(preview.pipe[1], (const unsigned char *)"P", 1) ? 0 : 1);
}
