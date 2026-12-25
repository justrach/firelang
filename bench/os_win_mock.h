/* The part of Windows that the buffers and Io.mapFile of runtime/os_win.c use on POSIX hosts. bench/check_os_win.py
   compiles os_win.c unchanged with this as <windows.h>. What is only declared here is for functions of os_win.c
   that no test calls and that the linker drops. A view ends where its last page ends, as on Windows, and a page
   without access follows it. */
#include <stdarg.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <wchar.h>

typedef void *HANDLE;
typedef int BOOL;
typedef unsigned char BYTE;
typedef uint32_t DWORD;
typedef int64_t LONG64;
typedef union { int64_t QuadPart; } LARGE_INTEGER;
typedef int SRWLOCK;
typedef struct { DWORD dwLowDateTime, dwHighDateTime; } FILETIME;
typedef struct { DWORD dwFileAttributes, dwVolumeSerialNumber, nNumberOfLinks, nFileIndexHigh, nFileIndexLow; FILETIME ftLastWriteTime; } BY_HANDLE_FILE_INFORMATION;
typedef struct { LARGE_INTEGER EndOfFile, AllocationSize; } FILE_STANDARD_INFO;
typedef struct { LARGE_INTEGER CreationTime, LastAccessTime, LastWriteTime, ChangeTime; DWORD FileAttributes; } FILE_BASIC_INFO;
typedef struct { DWORD NextEntryOffset, FileAttributes, FileNameLength; wchar_t FileName[1]; } FILE_ID_BOTH_DIR_INFO;
#define INVALID_HANDLE_VALUE ((HANDLE)(intptr_t)-1)
enum { FALSE, FILE_TYPE_DISK, FILE_TYPE_PIPE = 3, SRWLOCK_INIT = 0, STD_INPUT_HANDLE = -10, INFINITE = -1, DUPLICATE_SAME_ACCESS = 2,
    PAGE_WRITECOPY = 8, FILE_MAP_COPY = 1, FILE_BEGIN = 0, FILE_CURRENT, FILE_END, FILE_SHARE_READ = 1, FILE_SHARE_WRITE, FILE_SHARE_DELETE = 4,
    FILE_ATTRIBUTE_READONLY = 1, FILE_ATTRIBUTE_DIRECTORY = 16, FILE_ATTRIBUTE_REPARSE_POINT = 1024, FILE_FLAG_BACKUP_SEMANTICS = 1 << 25,
    FILE_FLAG_OPEN_REPARSE_POINT = 1 << 21, CP_UTF8 = 65001, MB_ERR_INVALID_CHARS = 8, WC_ERR_INVALID_CHARS = 128, CREATE_NEW = 1, CREATE_ALWAYS,
    OPEN_EXISTING, OPEN_ALWAYS, TRUNCATE_EXISTING, GENERIC_READ, GENERIC_WRITE, FILE_APPEND_DATA, FILE_READ_ATTRIBUTES, FILE_NAME_NORMALIZED = 0,
    ERROR_FILE_NOT_FOUND = 2, ERROR_PATH_NOT_FOUND, ERROR_ACCESS_DENIED = 5, ERROR_INVALID_HANDLE, ERROR_NO_MORE_FILES = 18, ERROR_SHARING_VIOLATION = 32,
    ERROR_HANDLE_EOF = 38, ERROR_NOT_SUPPORTED = 50, ERROR_BROKEN_PIPE = 109, ERROR_INVALID_NAME = 123, ERROR_DIRECTORY = 267, ALL_PROCESSOR_GROUPS = 65535,
    FileBasicInfo = 0, FileStandardInfo = 1, FileIdBothDirectoryInfo = 10 };
HANDLE CreateFileW(const wchar_t *, DWORD, DWORD, void *, DWORD, DWORD, HANDLE), ReOpenFile(HANDLE, DWORD, DWORD, DWORD);
wchar_t *GetEnvironmentStringsW(void);
FILE *_wpopen(const wchar_t *, const wchar_t *);
LONG64 InterlockedExchangeAdd64(volatile LONG64 *, LONG64), InterlockedDecrement64(volatile LONG64 *);
BOOL SetCurrentDirectoryW(const wchar_t *), QueryPerformanceCounter(LARGE_INTEGER *), QueryPerformanceFrequency(LARGE_INTEGER *);
void GetSystemTimePreciseAsFileTime(FILETIME *), SetLastError(DWORD);
DWORD GetLastError(void), GetFinalPathNameByHandleW(HANDLE, wchar_t *, DWORD, DWORD), GetCurrentDirectoryW(DWORD, wchar_t *), GetActiveProcessorCount(unsigned short);
BOOL GetFileInformationByHandle(HANDLE, BY_HANDLE_FILE_INFORMATION *), GetFileInformationByHandleEx(HANDLE, int, void *, DWORD);
BOOL SetFilePointerEx(HANDLE, LARGE_INTEGER, LARGE_INTEGER *, DWORD), GetConsoleMode(HANDLE, DWORD *), FreeEnvironmentStringsW(wchar_t *);
BOOL WriteFile(HANDLE, const void *, DWORD, DWORD *, void *), ReadFile(HANDLE, void *, DWORD, DWORD *, void *);
int MultiByteToWideChar(unsigned, DWORD, const char *, int, wchar_t *, int);
int WideCharToMultiByte(unsigned, DWORD, const wchar_t *, int, char *, int, const char *, BOOL *);
int _pclose(FILE *), _wsystem(const wchar_t *), _fileno(FILE *);
intptr_t _get_osfhandle(int);
void Sleep(DWORD);
#define AcquireSRWLockShared(l) ((void)(l))
#define ReleaseSRWLockShared(l) ((void)(l))
#define AcquireSRWLockExclusive(l) ((void)(l))
#define ReleaseSRWLockExclusive(l) ((void)(l))

/* A program without arguments. */
enum { _O_BINARY };
#define _setmode(fd, mode) ((void)0)
#define GetCommandLineW() 0
#define LocalFree(p) ((void)0)
static wchar_t *no_arguments[1];
static wchar_t **CommandLineToArgvW(int line, int *n) { (void)line; *n = 0; return no_arguments; }

/* What is open, mapped and allocated, and the call that the next mapping refuses. */
static struct { long handles, views, blocks; int refuse_mapping, refuse_view; } mock;
static HANDLE mock_open(int fd) { ++mock.handles; return (HANDLE)(intptr_t)(fd + 4096); }
static int mock_fd(HANDLE h) { return (int)(intptr_t)h - 4096; }
static HANDLE GetStdHandle(DWORD which) { return (HANDLE)(intptr_t)((int)STD_INPUT_HANDLE - (int)which + 4096); }
static HANDLE GetCurrentProcess(void) { return NULL; }
static BOOL DuplicateHandle(HANDLE a, HANDLE h, HANDLE b, HANDLE *out, DWORD c, BOOL d, DWORD e) { (void)a; (void)b; (void)c; (void)d; (void)e; *out = mock_open(mock_fd(h)); return 1; }
#define CloseHandle(h) (--mock.handles, (void)(h), 1)
static DWORD GetFileType(HANDLE h) { struct stat s; return fstat(mock_fd(h), &s) ? 0 : S_ISREG(s.st_mode) ? FILE_TYPE_DISK : FILE_TYPE_PIPE; }
static BOOL GetFileSizeEx(HANDLE h, LARGE_INTEGER *n) { struct stat s; if (fstat(mock_fd(h), &s)) return 0; n->QuadPart = s.st_size; return 1; }
static HANDLE CreateFileMappingW(HANDLE h, void *a, DWORD b, DWORD c, DWORD d, void *e) { (void)a; (void)b; (void)c; (void)d; (void)e; return mock.refuse_mapping ? NULL : mock_open(mock_fd(h)); }
static struct { void *at; size_t bytes; } mock_views[8];
static void *MapViewOfFile(HANDLE h, DWORD a, DWORD b, DWORD c, size_t n) {
    (void)a; (void)b; (void)c;
    const size_t page = (size_t)sysconf(_SC_PAGESIZE), bytes = (n + page - 1) / page * page; int i = 0;
    while (i < 8 && mock_views[i].at) ++i;
    if (mock.refuse_view || i == 8) return NULL;
    char *p = mmap(NULL, bytes + page, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p == MAP_FAILED) return NULL;
    if (mmap(p, n, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_FIXED, mock_fd(h), 0) == MAP_FAILED) {
        munmap(p, bytes + page);
        return NULL;
    }
    mock_views[i].at = p; mock_views[i].bytes = bytes + page; ++mock.views; return p;
}
static BOOL UnmapViewOfFile(void *p) { /* only what MapViewOfFile gave, and all of it */
    for (int i = 0; i < 8; ++i) if (p && mock_views[i].at == p) { munmap(p, mock_views[i].bytes); mock_views[i].at = NULL; --mock.views; return 1; }
    fprintf(stderr, "UnmapViewOfFile of what is no view\n"); _Exit(99);
}
static void *mock_block(void *p, int more) { mock.blocks += p ? more : 0; return p; }
#define malloc(n) mock_block(malloc(n), 1)
#define calloc(n, m) mock_block(calloc(n, m), 1)
#define realloc(p, n) mock_realloc(p, n)
#define free(p) mock_free(p)
static void *mock_realloc(void *p, size_t n) { void *q = (realloc)(p, n); mock.blocks += q && !p; return q; }
static void mock_free(void *p) { mock.blocks -= p != NULL; (free)(p); }
