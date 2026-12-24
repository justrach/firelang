// Expands the quoted includes of a Metal source file. The Metal compiler gets
// the source as one string, so it can't find a file next to the one that
// includes it. Conditions, macros and <system> includes stay its business, and
// a bad include becomes an #error, so it only counts where no #if skips it.
#include "sys_metal_internal.h"

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { MAX_DEPTH = 32, MAX_BYTES = 16 * 1024 * 1024 };

typedef struct {
    int root;                           // Directory of the loaded file. No include leaves it.
    NSString *folder;                   // Its name, for #line.
    NSMutableData *out;
    NSMutableArray<NSString *> *open;   // The files being expanded, outermost first.
    NSMutableArray<NSString *> *once;   // Files with #pragma once. The position names a macro.
    NSMutableArray<NSString *> *done;   // Files that would add nothing if included here again.
} Source;

static void put(Source *s, NSString *text) {
    [s->out appendData:[text dataUsingEncoding:NSUTF8StringEncoding]];
}

// What follows is this line of this file.
static void put_line(Source *s, unsigned line, NSString *name) {
    name = [name stringByReplacingOccurrencesOfString:@"\\" withString:@"\\\\"];
    name = [name stringByReplacingOccurrencesOfString:@"\"" withString:@"\\\""];
    name = [[name componentsSeparatedByCharactersInSet:NSCharacterSet.newlineCharacterSet] componentsJoinedByString:@"?"];
    put(s, [NSString stringWithFormat:@"#line %u \"%@\"\n", line, name]);
}

// Skips blanks and comments up to the end of a line. A block comment can stay
// open for the next line.
static const char *skip(const char *p, const char *end, BOOL *comment) {
    for (; p < end; ++p) {
        BOOL pair = end - p > 1;
        if (*comment) {
            if (pair && p[0] == '*' && p[1] == '/') { *comment = NO; ++p; }
        } else if (pair && p[0] == '/' && p[1] == '*') {
            *comment = YES; ++p;
        } else if (pair && p[0] == '/' && p[1] == '/') {
            return end;
        } else if (!isspace((unsigned char)*p)) {
            break;
        }
    }
    return p;
}

static NSString *identifier(const char *p, const char *end) {
    const char *q = p;
    while (q < end && (isalnum((unsigned char)*q) || *q == '_')) ++q;
    return [[NSString alloc] initWithBytes:p length:(NSUInteger)(q - p) encoding:NSUTF8StringEncoding];
}

static BOOL is(const char *p, const char *end, const char *word) {
    size_t n = strlen(word);
    return (size_t)(end - p) >= n && memcmp(p, word, n) == 0 && (p + n == end || !(isalnum((unsigned char)p[n]) || p[n] == '_'));
}

static void expand(Source *s, NSString *path, NSData *text, NSString *key, size_t rest);

// Puts an included file into the text. Returns NO to leave the line as it is.
// `rest` is how much the including files still have to add.
static BOOL include(Source *s, NSString *from, NSString *target, size_t rest) {
    NSString *path = [target hasPrefix:@"/"] ? target : [from.stringByDeletingLastPathComponent stringByAppendingPathComponent:target];
    int fd = openat(s->root, path.UTF8String, O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_RESOLVE_BENEATH);
    // The compiler has a good message for this, and may know the name itself.
    if (fd < 0 && (errno == ENOENT || errno == ENOTDIR)) return NO;
    struct stat st;
    const char *why = NULL;
    NSMutableData *text = nil;
    NSString *key = nil;
    if (fd < 0 || fstat(fd, &st) != 0) {
        why = errno == ENOTCAPABLE ? "it is outside the directory of the loaded file" : strerror(errno);
    } else if (!S_ISREG(st.st_mode)) {
        close(fd);
        return NO;
    } else {
        key = [NSString stringWithFormat:@"%d:%llu", st.st_dev, st.st_ino];
        size_t used = s->out.length + rest;
        if ([s->open containsObject:key]) why = "include cycle";
        else if ([s->done containsObject:key]) text = nil;
        else if (s->open.count > MAX_DEPTH) why = "includes are nested more than 32 deep";
        else if (used > MAX_BYTES || st.st_size > (off_t)(MAX_BYTES - used)) why = "the source is larger than 16 MiB";
        else {
            text = [NSMutableData dataWithLength:(NSUInteger)st.st_size];
            if (read(fd, text.mutableBytes, text.length) != (ssize_t)text.length) why = "it cannot be read";
            else if (![[NSString alloc] initWithData:text encoding:NSUTF8StringEncoding]) why = "it is not UTF-8 text";
        }
    }
    if (fd >= 0) close(fd);
    if (why) put(s, [NSString stringWithFormat:@"#error Cannot include \"%@\": %s\n", target, why]);
    else if (text) expand(s, path, text, key, rest);
    return YES;
}

static void expand(Source *s, NSString *path, NSData *text, NSString *key, size_t rest) {
    NSString *name = [s->folder stringByAppendingPathComponent:path], *guard = nil;
    NSMutableArray<NSNumber *> *ifs = [NSMutableArray array];   // For each open #if, how long `done` was.
    const char *p = text.bytes, *end = p + text.length;
    if (end - p >= 3 && memcmp(p, "\xEF\xBB\xBF", 3) == 0) p += 3;
    BOOL comment = NO, joined = NO, once = NO, guarded = NO, bare = NO, moved = NO, behind = NO;
    unsigned line = 1, directives = 0;
    [s->open addObject:key];
    put_line(s, 1, name);
    for (; p < end; ++line) {
        // An #if that skips an expanded file also skips the #line after it.
        if (behind && !joined && !comment) { put_line(s, line, name); behind = NO; }
        const char *eol = memchr(p, '\n', (size_t)(end - p)) ?: end;
        const char *q = skip(p, eol, &comment);
        BOOL directive = q < eol && *q == '#' && !joined;
        if (q < eol && !ifs.count && (!directive || directives)) bare = YES;
        if (directive) {
            [s->out appendBytes:p length:(NSUInteger)(q - p)];
            p = q;
            const char *word = skip(q + 1, eol, &comment);
            for (q = word; q < eol && isalpha((unsigned char)*q); ) ++q;
            q = skip(q, eol, &comment);
            ++directives;
            BOOL ifndef = is(word, eol, "ifndef"), endif = is(word, eol, "endif");
            if (ifndef || is(word, eol, "if") || is(word, eol, "ifdef")) {
                if (directives == 1 && ifndef) guard = identifier(q, eol);
                [ifs addObject:@(s->done.count)];
            } else if (ifs.count && (endif || (eol - word > 3 && memcmp(word, "el", 2) == 0))) {
                // What this branch included may be missing from here on.
                NSUInteger before = ifs.lastObject.unsignedIntegerValue;
                if (!endif && ifs.count == 1) guarded = NO;
                if (!guarded || ifs.count > 1) [s->done removeObjectsInRange:NSMakeRange(before, s->done.count - before)];
                behind = moved;
                if (endif) [ifs removeLastObject];
                if (!ifs.count) moved = NO;
            } else if (directives == 2 && guard && is(word, eol, "define") && is(q, eol, guard.UTF8String)) {
                q = skip(q + guard.length, eol, &comment);
                guarded = q == eol;
            } else if (is(word, eol, "pragma") && is(q, eol, "once") && !ifs.count && !once) {
                // To the compiler it is all one file, so a macro takes over.
                once = YES;
                if (![s->once containsObject:key]) [s->once addObject:key];
                [s->done addObject:key];
                NSString *macro = [NSString stringWithFormat:@"FIRE_METAL_ONCE_%lu", [s->once indexOfObject:key]];
                put(s, [NSString stringWithFormat:@"#ifndef %@\n#define %@\n", macro, macro]);
                put_line(s, line, name);
                p = q += 4;
            } else if (is(word, eol, "include") && q < eol && *q == '"') {
                const char *start = q + 1, *close = memchr(start, '"', (size_t)(eol - start));
                NSString *target = close ? [[NSString alloc] initWithBytes:start length:(NSUInteger)(close - start) encoding:NSUTF8StringEncoding] : nil;
                if (target && include(s, path, target, rest + (size_t)(end - eol))) {
                    put_line(s, line, name);
                    p = q = close + 1;
                    moved = ifs.count > 0;
                }
            }
        }
        // Find comments in the rest of the line, but not inside strings.
        while ((q = skip(q, eol, &comment)) < eol) {
            if (*q++ != '"') continue;
            while (q < eol && *q != '"') q += *q == '\\' && eol - q > 1 ? 2 : 1;
            if (q < eol) ++q;
        }
        const char *last = eol > p && eol[-1] == '\r' ? eol - 1 : eol;
        joined = last > p && last[-1] == '\\';
        [s->out appendBytes:p length:(NSUInteger)(eol - p)];
        [s->out appendBytes:"\n" length:1];
        p = eol < end ? eol + 1 : end;
    }
    // Neither a comment nor a joined line may reach into the including file.
    if (joined) put(s, @"\n");
    if (comment) { put(s, @"*/\n"); put_line(s, line, name); put(s, @"#error The file ends inside a comment\n"); }
    if (once) put(s, @"#endif\n");
    if (guarded && !bare) [s->done addObject:key];
    [s->open removeLastObject];
}

NSString *fire_metal_expand_includes(NSString *path, NSString *text) {
    NSString *folder = path.stringByDeletingLastPathComponent;
    struct stat st = {0};
    stat(path.UTF8String, &st);
    Source s = {
        .root = open(folder.length ? folder.UTF8String : ".", O_SEARCH | O_CLOEXEC), .folder = folder,
        .out = [NSMutableData data], .open = [NSMutableArray array], .once = [NSMutableArray array], .done = [NSMutableArray array],
    };
    if (s.root < 0) {
        fire_metal_set_errf("Failed opening the directory of %s: %s", path.UTF8String, strerror(errno));
        return nil;
    }
    NSString *key = [NSString stringWithFormat:@"%d:%llu", st.st_dev, st.st_ino];
    expand(&s, path.lastPathComponent, [text dataUsingEncoding:NSUTF8StringEncoding], key, 0);
    close(s.root);
    return [[NSString alloc] initWithData:s.out encoding:NSUTF8StringEncoding];
}
