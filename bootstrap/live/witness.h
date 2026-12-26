// A second integer context looks for a counterexample to a speculative
// remainder rewrite. Its only positive output is an actual SAT reply.
// The ordinary integer solver never receives candidate assumptions.
static struct {
    uint64_t mode, flagged, handle;
    void *ctx;
    size_t used, loaded, room;
    char *prefix;
    int active, tracking;
} witness;

uint64_t fire_mark_witness(uint64_t mode, uint64_t flagged) {
    witness.mode = mode;
    witness.flagged = flagged;
    return 0;
}

// Only decimal generated parameter names ever reach the inserted text.
// Variables constrained by literal equalities stay free, e.g. selectors.
// A large positive word gives common range checks a concrete test input.
// This is merely a proposal. Z3 checks all premises and the actual goal.
static size_t witness_assign(char *buf, size_t room, const char *local) {
    static const char decl[] = "(declare-const v";
    size_t used = 0;
    const char *p = local;
    while ((p = strstr(p, decl))) {
        p += sizeof decl - 1;
        const char *start = p;
        while (*p >= '0' && *p <= '9') ++p;
        if (p == start || p - start > 9 || strncmp(p, " Int)", 5)) continue;
        char eq[32];
        int n = snprintf(eq, sizeof eq, "(= v%.*s ", (int)(p-start), start);
        if (n < 0 || (size_t)n >= sizeof eq) return 0;
        if (strstr(local, eq)) continue;
        n = snprintf(buf+used, room-used, "(assert %s4294967295))", eq);
        if (n < 0 || (size_t)n >= room-used) return 0;
        used += n;
    }
    return used;
}

// Remember only the exact translated declarations and global assertions
// that preceded each push. There is one monotone prefix per integer handle.
// Reset, unsupported framing or allocation failure cannot trigger a hit.
static int witness_record(uint64_t handle, const char *s, size_t delta) {
    if (!strncmp(s, "(reset)", 7)) {
        witness.handle = handle;
        witness.used = witness.loaded = 0;
        witness.tracking = 1;
    }
    if (!witness.tracking || handle != witness.handle ||
        delta > SOLVER_LIMIT - witness.used) return 0;
    size_t need = witness.used + delta;
    if (need > witness.room) {
        size_t cap = witness.room ? witness.room : 8192;
        while (cap < need) cap *= 2;
        char *b = realloc(witness.prefix, cap);
        if (!b) return 0;
        witness.prefix = b;
        witness.room = cap;
    }
    if (delta) memcpy(witness.prefix + witness.used, s, delta);
    witness.used = need;
    return witness.used != 0;
}

static const char *try_witness(uint64_t handle, const char *s, const char *scope) {
    static const char tail[] = "(set-option :rlimit 20000)(check-sat)(set-option :rlimit 0)(pop 1)(get-info :assertion-stack-levels)";
    static const char level[] = "(get-info :assertion-stack-levels)";
    static const char zero[] = "(:assertion-stack-levels 0)\n";
    static const char sat[] = "sat\n(:assertion-stack-levels 0)\n";
    static const char unsat[] = "unsat\n(:assertion-stack-levels 0)\n";
    static const char unknown[] = "unknown\n(:assertion-stack-levels 0)\n";
    const char *end = strstr(scope, "(set-option ");
    if (!end || strcmp(end, tail) || strstr(scope+1, "(push ") ||
        strstr(scope, "(reset)") || strstr(scope, "(check-sat)") != end+sizeof "(set-option :rlimit 20000)"-1)
        return NULL;
    char extra[1024];
    size_t count = witness_assign(extra, sizeof extra, scope);
    if (!count) return NULL;
    size_t body = end - scope;
    size_t delta = scope - s;
    size_t size = witness.used + body + count + sizeof tail;
    if (size > SOLVER_LIMIT || size < sizeof level + delta) return NULL;
    char *buf = malloc(size);
    if (!buf) return NULL;
    if (!witness.ctx) witness.ctx = solver_context(0);
    if (!witness.ctx) { free(buf); return NULL; }
    size_t n = witness.used - witness.loaded;
    memcpy(buf, witness.prefix + witness.loaded, n);
    memcpy(buf+n, scope, body);
    memcpy(buf+n+body, extra, count);
    memcpy(buf+n+body+count, tail, sizeof tail);
    const char *reply = Z3_eval_smtlib2_string(witness.ctx, buf);
    int ok = reply && !strcmp(reply, sat);
    witness.loaded = ok || (reply && (!strcmp(reply, unsat) || !strcmp(reply, unknown))) ? witness.used : 0;
    if (!ok) { free(buf); return NULL; }

    // Only the ordinary, unmodified declarations advance the main cursor.
    // Require stack level zero there too. A failure takes the original
    // complete script including reset and the original local check.
    if (delta) {
        memcpy(buf, s, delta);
        memcpy(buf+delta, level, sizeof level);
        const char *loaded = ordinary_eval(handle, buf);
        if (!loaded || strcmp(loaded, zero)) {
            memcpy(buf, witness.prefix, witness.used);
            memcpy(buf+witness.used, scope, body+sizeof tail);
            const char *full = ordinary_eval(handle, buf);
            free(buf);
            witness.tracking = 0;
            return full;
        }
    }
    free(buf);
    solver_retry = 0;
    return sat;
}

const char *fire_solver_eval(uint64_t handle, const char *script) {
    uint64_t m = witness.mode;
    witness.mode = 0;
    if (!witness.active || (m != 20000 && m != 20001 && m != 300000) ||
        handle == SOLVER_INT || handle == SOLVER_BV) return ordinary_eval(handle, script);
    const char *scope = strstr(script, "(push 1)");
    if (!scope || !witness_record(handle, script, (size_t)(scope-script))) {
        witness.tracking = 0;
    } else if (m == 20000 && witness.flagged) {
        const char *sat = try_witness(handle, script, scope);
        if (sat) return sat;
    }
    return ordinary_eval(handle, script);
}
