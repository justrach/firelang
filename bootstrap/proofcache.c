// POSIX side of the compiler's check-only protocol (proofcache.fire). No
// solver or SQLite dependency is added to executables built by Fire.
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <sqlite3.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#ifdef __APPLE__
#include <CommonCrypto/CommonDigest.h>
#define SHA256 CC_SHA256
#else
#include <openssl/sha.h>
#endif

#define STORE "proof-cache"
#define DB STORE "/checks.sqlite3"
#define SOURCE_LIMIT 1048576
#define DECLARATION_LIMIT 262144 // proofReuse sends no more for one declaration

typedef unsigned char Digest[32];
typedef struct { uint64_t id; Digest key; int hit; } Proof;
// Declarations arrive in increasing arena order. The shortest possible
// declaration consumes more than eight bytes of the checked input budget.
static Proof proofs[SOURCE_LIMIT / 8];
static size_t count, hits;
static sqlite3 *db;
static sqlite3_stmt *lookup;

static int exact(int fd, void *buffer, size_t n) {
    unsigned char *p = buffer;
    while (n) {
        ssize_t got = read(fd, p, n);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0) return 0;
        p += got;
        n -= got;
    }
    return 1;
}

static int fingerprint(const char *path, Digest digest) {
    int fd = open(path, O_RDONLY);
    struct stat st;
    if (fd < 0) return 0;
    int ok = !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_size > 0 && st.st_size <= 128 * 1024 * 1024;
    void *data = ok ? malloc((size_t)st.st_size) : NULL;
    ok = data && exact(fd, data, (size_t)st.st_size) && SHA256(data, (size_t)st.st_size, digest);
    free(data);
    close(fd);
    return ok;
}

static int safe(const char *name, int directory, mode_t forbidden) {
    struct stat st;
    if (lstat(name, &st)) return !directory && errno == ENOENT;
    return st.st_uid == geteuid() && !(st.st_mode & forbidden) &&
           (directory ? S_ISDIR(st.st_mode) : S_ISREG(st.st_mode) && st.st_nlink == 1);
}

static void disable(void) {
    fprintf(stderr, "fire: proof cache disabled: unsafe store or SQLite unavailable\n");
    sqlite3_finalize(lookup);
    lookup = NULL;
    sqlite3_close(db);
    db = NULL;
}

static int sql(const char *text) {
    return sqlite3_exec(db, text, NULL, NULL, NULL) == SQLITE_OK;
}

static void open_store(int trusted) {
    umask(077);
    if (!trusted || (mkdir(STORE, 0700) && errno != EEXIST) || !safe(STORE, 1, 077) || !safe(DB, 0, 077) ||
        sqlite3_open(DB, &db) != SQLITE_OK || sqlite3_busy_timeout(db, 100) != SQLITE_OK ||
        !sql("PRAGMA trusted_schema=OFF; CREATE TABLE IF NOT EXISTS proofs "
             "(digest BLOB PRIMARY KEY, receipt BLOB NOT NULL) WITHOUT ROWID") ||
        sqlite3_prepare_v2(db, "SELECT receipt FROM proofs WHERE digest=?", -1, &lookup, NULL) != SQLITE_OK)
        disable();
}

static int checksum(const Digest key, Digest receipt) {
    return SHA256(key, sizeof(Digest), receipt) != NULL;
}

static int known(const Digest key) {
    if (!db) return 0;
    Digest expected;
    int rc = sqlite3_bind_blob(lookup, 1, key, sizeof(Digest), SQLITE_STATIC);
    if (rc == SQLITE_OK) rc = sqlite3_step(lookup);
    int hit = rc == SQLITE_ROW && sqlite3_column_type(lookup, 0) == SQLITE_BLOB &&
              sqlite3_column_bytes(lookup, 0) == sizeof(Digest) && checksum(key, expected) &&
              sqlite3_column_blob(lookup, 0) && !memcmp(expected, sqlite3_column_blob(lookup, 0), sizeof(Digest));
    sqlite3_reset(lookup);
    if (rc != SQLITE_ROW && rc != SQLITE_DONE) disable();
    return hit;
}

// No write lock while Z3 runs. Publish only after the footer and exit 0.
static void publish(void) {
    if (!db || hits == count) return;
    sqlite3_stmt *insert = NULL;
    int ok = sql("BEGIN IMMEDIATE") && sqlite3_prepare_v2(db,
        "INSERT OR REPLACE INTO proofs VALUES (?,?)", -1, &insert, NULL) == SQLITE_OK;
    for (size_t i = 0; ok && i < count; ++i) {
        if (proofs[i].hit) continue;
        Digest receipt;
        ok = checksum(proofs[i].key, receipt) &&
             sqlite3_bind_blob(insert, 1, proofs[i].key, sizeof(Digest), SQLITE_STATIC) == SQLITE_OK &&
             sqlite3_bind_blob(insert, 2, receipt, sizeof(Digest), SQLITE_TRANSIENT) == SQLITE_OK &&
             sqlite3_step(insert) == SQLITE_DONE && sqlite3_reset(insert) == SQLITE_OK;
    }
    sqlite3_finalize(insert);
    if (!ok || !sql("COMMIT")) disable();
}

static int by_id(const void *key, const void *item) {
    uint64_t a = *(const uint64_t *)key, b = ((const Proof *)item)->id;
    return a < b ? -1 : a > b;
}

static int exchange(int fd, const Digest compiler, const Digest helper) {
    struct { Digest compiler, helper; uint64_t solver[3]; } context;
    Digest active, prefix;
    memcpy(context.compiler, compiler, sizeof(Digest));
    memcpy(context.helper, helper, sizeof(Digest));
    if (!exact(fd, context.solver, sizeof context.solver) || !fingerprint("firec", active) ||
        memcmp(compiler, active, sizeof active) || !SHA256((const unsigned char *)&context, sizeof context, prefix)) return 0;
    for (;;) {
        uint64_t header[3];
        if (!exact(fd, header, sizeof header)) return 0;
        uint64_t id = header[0], bytes = header[1], deps = header[2];
        if (!id && !bytes && !deps) return 1;
        if (!id || !bytes || bytes > DECLARATION_LIMIT || deps > bytes || count >= SOURCE_LIMIT / 8 ||
            (count && id <= proofs[count - 1].id)) return 0;
        // Fixed-length prefix and ordered transitive digests followed by the
        // framed source. IDs and whitespace between declarations are local.
        size_t end = sizeof prefix + deps * sizeof(Digest);
        size_t length = end + sizeof bytes + bytes;
        unsigned char *material = malloc(length);
        if (!material) return 0;
        memcpy(material, prefix, sizeof prefix);
        int eligible = 1;
        for (size_t i = 0; i < deps; ++i) {
            uint64_t ref;
            if (!exact(fd, &ref, sizeof ref)) { free(material); return 0; }
            const Proof *callee = bsearch(&ref, proofs, count, sizeof(Proof), by_id);
            if (!callee) eligible = 0; // bypass this declaration and all its callers
            else memcpy(material + sizeof prefix + i * sizeof(Digest), callee->key, sizeof(Digest));
        }
        memcpy(material + end, &bytes, sizeof bytes);
        if (!exact(fd, material + end + sizeof bytes, bytes)) { free(material); return 0; }
        unsigned char reply = 0;
        if (eligible) {
            Proof *p = &proofs[count++];
            p->id = id;
            if (!SHA256(material, length, p->key)) { free(material); return 0; }
            reply = p->hit = known(p->key);
            hits += reply;
        }
        free(material);
        if (write(fd, &reply, 1) != 1) return 0;
    }
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    int trusted = safe(argv[1], 1, 022);
    int pair[2];
    Digest compiler, helper;
    if (chdir(argv[1]) || !fingerprint("firec", compiler) || !fingerprint("fireproof", helper) ||
        socketpair(AF_UNIX, SOCK_STREAM, 0, pair)) {
        fputs("fire: cannot initialize incremental checker\n", stderr);
        return 1;
    }
    pid_t child = fork();
    if (child < 0) { perror("fire: fork"); return 1; }
    if (!child) {
        close(pair[0]);
        if (dup2(pair[1], STDOUT_FILENO) < 0) _exit(1);
        close(pair[1]);
        execl("./firec", "firec", "--incremental", (char *)NULL);
        perror("fire: launch compiler");
        _exit(1);
    }
    close(pair[1]);
    signal(SIGPIPE, SIG_IGN);
    open_store(trusted);
    int complete = exchange(pair[0], compiler, helper);
    close(pair[0]);
    int status;
    while (waitpid(child, &status, 0) < 0) if (errno != EINTR) return 1;
    int ok = WIFEXITED(status) && WEXITSTATUS(status) == 0;
    if (complete && ok) publish();
    if (!WIFEXITED(status) || (ok && !complete)) fputs("fire: incomplete proof cache protocol\n", stderr);
    sqlite3_finalize(lookup);
    sqlite3_close(db);
    const char *stats = getenv("FIRE_INTERNAL_CHECK_STATS");
    if (stats && !strcmp(stats, "3")) dprintf(3, "{\"hits\":%zu,\"misses\":%zu}\n", hits, count - hits);
    else fprintf(stderr, "proof cache: hits=%zu misses=%zu\n", hits, count - hits);
    return complete && ok ? 0 : 1;
}
