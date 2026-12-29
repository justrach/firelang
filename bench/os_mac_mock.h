/* What runtime/os.c takes from Darwin to read directories, on Linux: bench/check_bulk.py compiles os.c unchanged
   with this as <sys/attr.h> and with __APPLE__ in place of __linux__. getattrlistbulk gives records as XNU packs
   them (bsd/vfs/vfs_attrlist.c), filled by fstatat, and now and then one of those that os.c must not trust:
   with an error, without an attribute, of a mount point or a firmlink. */
#include <stdio.h>
#include <sys/syscall.h>
enum vtagtype { VT_CIFS = 23, VT_APFS = 25 };
typedef struct { int32_t attr_dataoffset; uint32_t attr_length; } attrreference_t;
typedef struct { uint32_t commonattr, volattr, dirattr, fileattr, forkattr; } attribute_set_t;
struct attrlist { uint16_t bitmapcount, reserved; uint32_t commonattr, volattr, dirattr, fileattr, forkattr; };
#define dev_t int32_t
#define st_atimespec st_atim
#define st_mtimespec st_mtim
#define st_ctimespec st_ctim
#define ATTR_BIT_MAP_COUNT 5
#define ATTR_CMN_NAME 0x1U
#define ATTR_CMN_DEVID 0x2U
#define ATTR_CMN_OBJTYPE 0x8U
#define ATTR_CMN_OBJTAG 0x10U
#define ATTR_CMN_ACCESSMASK 0x20000U
#define ATTR_CMN_FLAGS 0x40000U
#define ATTR_CMN_FILEID 0x2000000U
#define ATTR_CMN_ERROR 0x20000000U
#define ATTR_CMN_RETURNED_ATTRS 0x80000000U
#define ATTR_DIR_ENTRYCOUNT 2U
#define ATTR_DIR_MOUNTSTATUS 4U
#define ATTR_DIR_ALLOCSIZE 8U
#define ATTR_FILE_LINKCOUNT 1U
#define ATTR_FILE_ALLOCSIZE 4U
#define ATTR_FILE_DATALENGTH 0x200U
#define SF_FIRMLINK 0x800000U
#define SF_DATALESS 0x40000000U
#define SF_SYNTHETIC 0xc0000000U
#define POSIX_SPAWN_CLOEXEC_DEFAULT 0
#define F_SETNOSIGPIPE F_GETFD /* Linux has nothing like it, and fdu starts no programs */

static char *mock_put(char *p, uint64_t v, size_t bytes) { memcpy(p, &v, bytes); return p + bytes; }
/* The entries of a directory without . and .., or -1. */
static int mock_inside(int fd, const char *name) {
    int d = openat(fd, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC); DIR *dir = d < 0 ? NULL : fdopendir(d); int n = -2;
    if (!dir) return -1;
    while (readdir(dir)) ++n;
    closedir(dir); return n;
}
/* One record at p, which has room for it. */
static size_t mock_record(char *p, int fd, const char *name, const struct stat *s, const struct stat *top) {
    const int dir = S_ISDIR(s->st_mode), covered = dir && s->st_dev != top->st_dev;
    const char *hint = dir ? getenv("FIRE_MOCK_BULK_HINT") : NULL;
    const int strange = covered || hint ? 0 : (int)(s->st_ino % 13), wrong = covered || (dir && strange == 1);
    int inside = dir ? mock_inside(fd, name) : 0;
    uint32_t tag = VT_APFS, flags = dir && strange == 1 ? SF_FIRMLINK : 0;
    uint64_t ino = wrong ? 2 : s->st_ino;
    /* Isolate the count from the random omissions above. SMB can report a supported
       count of zero for a nonempty directory. Exercise the same ambiguity on APFS. */
    if (hint) {
        ino = 3;
        if (strcmp(hint, "apfs")) inside = 0;
        if (!strcmp(hint, "smb")) tag = VT_CIFS;
        if (!strcmp(hint, "dataless")) flags = SF_DATALESS;
        if (!strcmp(hint, "synthetic")) flags = SF_SYNTHETIC & ~SF_DATALESS;
        if (!strncmp(hint, "root", 4)) ino = strtoul(hint + 4, NULL, 10);
    }
    attribute_set_t got = {ATTR_CMN_RETURNED_ATTRS | ATTR_CMN_NAME, 0, 0, 0, 0}; char *at = p + 24, *ref;
    if (strange == 2) { got.commonattr |= ATTR_CMN_ERROR; at = mock_put(at, EIO, 4); }
    ref = at; at += 8;
    if (strange != 2) {
        const uint32_t type = S_ISREG(s->st_mode) ? 1 : dir ? 2 : S_ISBLK(s->st_mode) ? 3 : S_ISCHR(s->st_mode) ? 4 : S_ISLNK(s->st_mode) ? 5 : S_ISSOCK(s->st_mode) ? 6 : 7;
        got.commonattr |= ATTR_CMN_DEVID | ATTR_CMN_OBJTYPE | ATTR_CMN_ACCESSMASK | ATTR_CMN_FLAGS | ATTR_CMN_FILEID;
        at = mock_put(mock_put(at, wrong ? top->st_dev : s->st_dev, 4), type, 4);
        if (!hint || strcmp(hint, "no-tag")) {
            got.commonattr |= ATTR_CMN_OBJTAG;
            at = mock_put(at, tag, 4);
        }
        at = mock_put(mock_put(at, wrong ? 0 : s->st_mode, 4), flags, 4);
        at = mock_put(at, ino, 8);
        if (dir) {
            got.dirattr = ATTR_DIR_MOUNTSTATUS | ATTR_DIR_ALLOCSIZE | (inside < 0 ? 0 : ATTR_DIR_ENTRYCOUNT);
            if (inside >= 0) at = mock_put(at, (uint64_t)(wrong ? 0 : inside), 4);
            at = mock_put(mock_put(at, covered, 4), wrong ? 1 << 20 : (uint64_t)s->st_blocks * 512, 8);
        } else {
            got.fileattr = ATTR_FILE_LINKCOUNT | ATTR_FILE_DATALENGTH | (strange == 3 ? 0 : ATTR_FILE_ALLOCSIZE);
            at = mock_put(at, s->st_nlink, 4);
            if (strange != 3) at = mock_put(at, (uint64_t)s->st_blocks * 512, 8);
            at = mock_put(at, (uint64_t)s->st_size, 8);
        }
    }
    const size_t n = strlen(name) + 1, whole = ((size_t)(at - p) + n + 7) & ~(size_t)7;
    attrreference_t where = {(int32_t)(at - ref), (uint32_t)n}; uint32_t length = (uint32_t)whole;
    memset(at, 0, whole - (size_t)(at - p)); memcpy(at, name, n);
    memcpy(p, &length, 4); memcpy(p + 4, &got, sizeof(got)); memcpy(ref, &where, 8); return whole;
}
static int getattrlistbulk(int fd, void *list, void *buf, size_t size, uint64_t options) {
    const struct attrlist *al = list; struct stat top, s; int count = 0; char *out = buf, *const end = out + size;
    const uint32_t all = ATTR_CMN_NAME | ATTR_CMN_RETURNED_ATTRS | ATTR_CMN_ERROR | ATTR_CMN_DEVID | ATTR_CMN_OBJTYPE |
                         ATTR_CMN_OBJTAG | ATTR_CMN_ACCESSMASK | ATTR_CMN_FLAGS | ATTR_CMN_FILEID;
    if (al->bitmapcount != 5 || al->commonattr != all || al->volattr || al->forkattr || al->dirattr != 14 || al->fileattr != 0x205 || options) {
        fprintf(stderr, "getattrlistbulk: not in the stand-in\n"); _Exit(99);
    }
    /* Single-directory probes can deny the first call or the next one after a batch. */
    static _Thread_local unsigned calls;
    const char *deny = getenv("FIRE_MOCK_BULK_DENY_CALL");
    if (deny && ++calls == strtoul(deny, NULL, 10)) { errno = EACCES; return -1; }
    if (fstatat(fd, ".", &top, 0)) return -1; /* it wants the permission to search, too */
    while (!count) {
        uint64_t in[512]; off_t at = lseek(fd, 0, SEEK_CUR); long got = syscall(SYS_getdents64, fd, in, sizeof(in));
        if (got <= 0) return (int)got;
        for (char *p = (char *)in; p < (char *)in + got;) {
            const struct dirent *de = (void *)p; char record[512]; const char *name = de->d_name; p += de->d_reclen;
            if (strcmp(name, ".") && strcmp(name, "..") && !fstatat(fd, name, &s, AT_SYMLINK_NOFOLLOW)) {
                size_t n = mock_record(record, fd, name, &s, &top);
                if (n > (size_t)(end - out)) { lseek(fd, at, SEEK_SET); if (!count) errno = ERANGE; return count ? count : -1; }
                memcpy(out, record, n); out += n; ++count;
            }
            at = de->d_off;
        }
    }
    return count;
}

/* An entry as readdir gives it on macOS, with the length of its name. */
struct mac_dirent { uint8_t d_type; uint16_t d_namlen; char d_name[1024]; };
static struct mac_dirent *mac_readdir(DIR *dir) {
    static _Thread_local struct mac_dirent e; const struct dirent *de = readdir(dir);
    if (!de) return NULL;
    e.d_type = de->d_type; e.d_namlen = (uint16_t)strlen(de->d_name); memcpy(e.d_name, de->d_name, e.d_namlen + 1u); return &e;
}
#define dirent mac_dirent
#define readdir mac_readdir
