/* Stage zero only: seed compiler.fire seed.c
 * Translate the trusted compiler, never user programs. No type checking or
 * proofs here: the next stage recompiles the same sources with --system.
 */
#include <ctype.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Keep the generated translation unit standalone, including on hosts that
 * have the Z3 library but no development headers. All Fire values are words.
 * memcpy permits unaligned loads and reading argv without type punning. */
static const char runtime[] =
    "#ifdef __linux__\n#define _GNU_SOURCE\n#endif\n"
    "#include <stdint.h>\n#include <stdlib.h>\n#include <string.h>\n"
    "typedef uint64_t W;\n"
    "#if defined(__aarch64__) || defined(__arm64__) || defined(_M_ARM64)\n"
    "#define ARCH(arm,x64) arm\n"
    "#elif defined(__x86_64__) || defined(_M_X64)\n"
    "#define ARCH(arm,x64) x64\n"
    "#else\n#error Unsupported Fire architecture\n#endif\n"
    "#ifdef _WIN32\n"
    "#include <io.h>\n#include <fcntl.h>\n#include <process.h>\n"
    "#define f_rtTarget() ARCH(5,2)\n"
    "#define f_sys_read(fd,p,n) _read((int)fd,(void*)p,(unsigned)n)\n"
    "#define f_sys_write(fd,p,n) _write((int)fd,(const void*)p,(unsigned)n)\n"
    "#define f_sys_P_close(fd) 0\n#define f_sys_P_getpid() 0\n#define f_sys_P_kill(p, s) 0\n"
    "#define f_sys_P_fork() 0\n#define f_sys_P_pipe(p) 0\n#define f_sys_P_sysconf(n) 0\n"
    "#define f_sys_P_mmap(a,n,p,f,d,o) 1\n#define f_sys_P_syscall(n,a,b,c) 0\n"
    "#else\n#include <signal.h>\n#include <unistd.h>\n#include <sys/mman.h>\n"
    "#define f_sys_P_close(fd) close((int)fd)\n#define f_sys_P_getpid() getpid()\n"
    "#define f_sys_P_kill(p, s) kill((int)(p), (int)(s))\n#define f_sys_P_fork() fork()\n"
    "#define f_sys_P_pipe(p) pipe((int*)p)\n#define f_sys_P_sysconf(n) sysconf((int)n)\n"
    "#define f_sys_P_mmap(a,n,p,f,d,o) (W)mmap((void*)a,n,(int)p,(int)f,(int)d,(off_t)o)\n"
    "#ifdef __APPLE__\n#define f_rtTarget() ARCH(0,3)\n"
    "#define f_sys_P_syscall(n,a,b,c) 0\n"
    "#elif defined(__linux__)\n#define f_rtTarget() ARCH(4,1)\n"
    "#define f_sys_P_syscall(n,a,b,c) syscall((long)n,a,b,c)\n"
    "#else\n#error Unsupported Fire OS\n#endif\n"
    "#define f_sys_read(fd,p,n) read((int)fd,(void*)p,n)\n"
    "#define f_sys_write(fd,p,n) write((int)fd,(const void*)p,n)\n"
    "#endif\n"
    "static W root;\n"
    "static W load(W p, size_t n) { W v = 0; memcpy(&v,(void*)p,n); return v; }\n"
    "static W store(W p, W v, size_t n) { memcpy((void*)p,&v,n); return v; }\n"
    "#define f_rtRoot() root\n#define f_rtSetRoot(p) (root = (p))\n"
    "#define f_rtLoad(p) load(p,8)\n#define f_rtStore(p,v) store(p,v,8)\n"
    "#define f_rtWord(p) load(p,4)\n#define f_rtSetWord(p,v) store(p,v,4)\n"
    "#define f_rtHalf(p) load(p,2)\n#define f_rtSetHalf(p,v) store(p,v,2)\n"
    "#define f_rtByte(p) load(p,1)\n#define f_rtSetByte(p,v) store(p,v,1)\n"
    "#define f_sys_strlen(p) strlen((const char*)p)\n"
    "#define f_sys_strcmp(a,b) strcmp((const char*)a,(const char*)b)\n"
    "#define f_sys_strncmp(a,b,n) strncmp((const char*)a,(const char*)b,n)\n"
    "#define f_sys_memcmp(a,b,n) memcmp((const void*)a,(const void*)b,n)\n"
    "#define f_sys_memcpy(a,b,n) (W)memcpy((void*)a,(const void*)b,n)\n"
    "#define f_sys_calloc(n,s) (W)calloc(n,s)\n"
    "#define f_sys_exit(n) (exit((int)n),0)\n"
    "#define f_sys__exit(n) (_exit((int)n),0)\n"
    "#define f_sys_getenv(p) (W)getenv((const char*)p)\n#define f_sys_atoi(p) (W)atoi((const char*)p)\n"
    "extern void *Z3_mk_config(void), *Z3_mk_context(void*);\n"
    "extern void Z3_get_version(unsigned*,unsigned*,unsigned*,unsigned*);\n"
    "#define f_sys_Z3_get_version(a,b,c,d) (Z3_get_version((unsigned*)a,(unsigned*)b,(unsigned*)c,(unsigned*)d),0)\n"
    "extern void Z3_del_config(void*), Z3_del_context(void*);\n"
    "extern const char *Z3_eval_smtlib2_string(void*,const char*);\n"
    "extern void Z3_set_error_handler(void*,void*);\n"
    "#define f_sys_Z3_set_error_handler(c,h) (Z3_set_error_handler((void*)c,(void*)h),0)\n"
    "#define f_sys_Z3_mk_config() (W)Z3_mk_config()\n"
    "#define f_sys_Z3_mk_context(p) (W)Z3_mk_context((void*)p)\n"
    "#define f_sys_Z3_del_config(p) (Z3_del_config((void*)p),0)\n"
    "#define f_sys_Z3_del_context(p) (Z3_del_context((void*)p),0)\n"
    "#define f_sys_Z3_eval_smtlib2_string(c,p) (W)Z3_eval_smtlib2_string((void*)c,(const char*)p)\n";

static const char entry[] =
    "int main(int argc, char **argv) {\n"
    "#ifdef _WIN32\n_setmode(0,_O_BINARY); _setmode(1,_O_BINARY);\n#endif\n"
    "return (int)f_main(argc,(W)argv);\n}\n";

enum { LIMIT = 1048576, ARGS = 8 }; /* The seed reads only the compiler source. */
static char source[LIMIT + 2], spelling[2 * LIMIT + 1];
static char *cursor, *free_text, *token;
static FILE *out;

static void error(const char *message) {
    fprintf(stderr, "seed: byte %ld: %s\n", (long)(cursor - source), message);
    exit(1);
}

static int same(const char *a, const char *b) { return strcmp(a, b) == 0; }
static int letter(char c) { return c == '_' || isalpha((unsigned char)c); }

static void scan(void) {
    while (1) {
        while (isspace((unsigned char)*cursor)) ++cursor;
        if (strncmp(cursor, "--", 2)) break;
        cursor += strcspn(cursor, "\r\n");
    }
    char *start = cursor;
    if (letter(*cursor) || isdigit((unsigned char)*cursor)) {
        while (letter(*cursor) || isdigit((unsigned char)*cursor)) ++cursor;
    } else if (*cursor == '"') {
        ++cursor;
        cursor += strcspn(cursor, "\"\r\n");
        if (*cursor != '"') error("unterminated string");
        ++cursor;
    } else if (*cursor) {
        char c = *cursor++;
        if ((strchr(":!<>=", c) && *cursor == '=') || (c == '-' && *cursor == '>') ||
            ((c == '&' || c == '|') && *cursor == c)) ++cursor;
    }
    /* Each token needs at most one extra byte, for its terminator. */
    token = free_text;
    while (start < cursor) *free_text++ = *start++;
    *free_text++ = 0;
}

static char *take(void) {
    char *s = token;
    if (!*s) error("unexpected end of source");
    scan();
    return s;
}

static int eat(const char *s) {
    if (!same(token, s)) return 0;
    take();
    return 1;
}

static void need(const char *s) {
    if (!eat(s)) {
        fprintf(stderr, "seed: byte %ld: expected '%s', got '%s'\n", (long)(cursor - source), s, token);
        exit(1);
    }
}

static char *name(void) {
    if (!letter(*token)) error("expected identifier");
    return take();
}

static int precedence(const char *s) {
    if (same(s, "->")) return 1;
    if (same(s, "||")) return 2;
    if (same(s, "&&")) return 3;
    if (same(s, "=") || same(s, "==") || same(s, "!=")) return 4;
    if (same(s, "<") || same(s, ">") || same(s, "<=") || same(s, ">=")) return 5;
    if (same(s, "+") || same(s, "-")) return 6;
    if (same(s, "*") || same(s, "/") || same(s, "%")) return 7;
    return 0;
}

typedef struct Expr {
    enum { ATOM, CALL, LET, IF, NOT, BINARY } kind;
    char *text;
    struct Expr *a, *b, *c, *next;
    int slot;
} Expr;

/* Reuse the tree storage for each definition. Every node consumes a token. */
static Expr nodes[LIMIT];
static int count, arity;
static char *function, *params[ARGS];

static Expr *node(void) {
    Expr *e = &nodes[count++];
    *e = (Expr){ .text = take(), .slot = count };
    return e;
}

static Expr *expr(int min);

static Expr *prefix(void) {
    if (eat("(")) {
        Expr *e = expr(1);
        need(")");
        return e;
    }
    Expr *e = node();
    if (same(e->text, "if")) {
        e->kind = IF;
        e->a = expr(1); need("then");
        e->b = expr(1); need("else");
        e->c = expr(1);
    } else if (same(e->text, "let")) {
        e->kind = LET;
        e->text = name(); need(":=");
        e->a = expr(1); need(";");
        e->b = expr(1);
    } else if (same(e->text, "!")) {
        e->kind = NOT;
        e->a = expr(8);
    } else if (letter(*e->text) && eat("(")) {
        e->kind = CALL;
        Expr **arg = &e->a;
        if (!eat(")")) {
            do {
                *arg = expr(1);
                arg = &(*arg)->next;
            } while (eat(","));
            need(")");
        }
    }
    return e;
}

static Expr *expr(int min) {
    Expr *left = prefix();
    int level;
    while ((level = precedence(token)) >= min) {
        Expr *op = node();
        op->kind = BINARY;
        op->a = left;
        op->b = expr(level == 1 ? level : level + 1); /* -> associates right */
        left = op;
    }
    return left;
}

static void atom(const char *s) {
    if (*s == '"') {
        fputs("(W)\"", out);
        /* Fire strings have no escapes. Quote bytes, not C syntax. */
        while (*++s != '"') fprintf(out, "\\%03o", (unsigned char)*s);
        fputc('"', out);
    } else if (isdigit((unsigned char)*s)) {
        unsigned long long value = 0;
        for (; *s; ++s) {
            if (*s == '_') continue;
            unsigned digit = *s - '0';
            if (digit > 9 || value > (UINT64_MAX - digit) / 10) error("invalid u64 literal");
            value = 10 * value + digit;
        }
        fprintf(out, "%lluULL", value);
    } else if (same(s, "true") || same(s, "false")) {
        fprintf(out, "%d", same(s, "true"));
    } else {
        if (!letter(*s)) error("expected expression");
        fprintf(out, "v_%s", s);
    }
}

/* Slot zero is the return value. Propagate it only through tail positions.
 * Materialize even simple arguments left to right, so a tail call can safely
 * permute the parameters, and C never chooses the order of Fire effects. */
static void emit(Expr *e, int dst) {
    const char *s = e->text;
    if (e->kind == CALL) {
        int n = 0;
        for (Expr *a = e->a; a; a = a->next) {
            emit(a, a->slot);
            ++n;
        }
        if (dst == 0 && same(s, function)) {
            if (n != arity) error("wrong self-call arity");
            int i = 0;
            for (Expr *a = e->a; a; a = a->next)
                fprintf(out, "v_%s = t[%d];\n", params[i++], a->slot);
            fputs("continue;\n", out);
        } else {
            fprintf(out, "t[%d] = f_%s(", dst, s);
            for (Expr *a = e->a; a; a = a->next)
                fprintf(out, "t[%d]%s", a->slot, a->next ? "," : "");
            fputs(");\n", out);
        }
        return;
    }
    if (e->kind == ATOM) {
        fprintf(out, "t[%d] = ", dst);
        atom(s);
        fputs(";\n", out);
        return;
    }
    int a = e->a->slot;
    emit(e->a, a);
    if (e->kind == LET) {
        fprintf(out, "{ W v_%s = t[%d]; (void)v_%s;\n", s, a, s);
        emit(e->b, dst);
        fputs("}\n", out);
    } else if (e->kind == IF) {
        fprintf(out, "if (t[%d]) {\n", a);
        emit(e->b, dst);
        fputs("} else {\n", out);
        emit(e->c, dst);
        fputs("}\n", out);
    } else if (e->kind == NOT) {
        fprintf(out, "t[%d] = !t[%d];\n", dst, a);
    } else if (precedence(s) <= 3) {
        /* Implication is !left || right. */
        fprintf(out, "t[%d] = %st[%d];\n", dst, same(s, "->") ? "!" : "", a);
        fprintf(out, "if (%st[%d]) {\n", same(s, "&&") ? "" : "!", dst);
        emit(e->b, dst);
        fputs("}\n", out);
    } else {
        int b = e->b->slot;
        emit(e->b, b);
        fprintf(out, "t[%d] = t[%d] %s t[%d];\n", dst, a, same(s, "=") ? "==" : s, b);
    }
}

/* No type means u64. */
static void type(void) {
    if (eat(":") && !eat("u64")) need("bool");
}

static void definition(int prototypes) {
    eat("partial");
    need("def");
    function = name();
    need("(");
    arity = count = 0;
    if (!eat(")")) {
        do {
            if (arity == ARGS) error("too many parameters");
            params[arity++] = name();
            type();
        } while (eat(","));
        need(")");
    }
    type();
    need(":=");
    Expr *body = expr(1);
    fprintf(out, "W f_%s(", function);
    if (!arity) fputs("void", out);
    for (int i = 0; i < arity; ++i)
        fprintf(out, "%sW v_%s", i ? "," : "", params[i]);
    if (prototypes) {
        fputs(");\n", out);
    } else {
        fprintf(out, ") {\nfor (;;) {\nW t[%d];\n", count + 1);
        emit(body, 0);
        fputs("return t[0];\n}\n}\n", out);
    }
}

int main(int argc, char **argv) {
    if (argc != 3) {
        fputs("usage: seed compiler.fire seed.c\n", stderr);
        return 2;
    }
    FILE *in = fopen(argv[1], "rb");
    if (!in) { perror(argv[1]); return 1; }
    size_t n = fread(source, 1, LIMIT + 1, in);
    if (ferror(in) || fclose(in)) { perror(argv[1]); return 1; }
    if (n > LIMIT || memchr(source, 0, n)) {
        fputs("seed: expected compiler source up to 1 MiB\n", stderr);
        return 1;
    }
    out = fopen(argv[2], "wb");
    if (!out) { perror(argv[2]); return 1; }
    fputs(runtime, out);
    /* Emit all prototypes first: trusted compiler functions can call forward. */
    for (int prototypes = 1; prototypes >= 0; --prototypes) {
        cursor = source;
        free_text = spelling;
        scan();
        while (*token) definition(prototypes);
    }
    fputs(entry, out);
    if (ferror(out) || fclose(out)) { perror(argv[2]); return 1; }
    return 0;
}
