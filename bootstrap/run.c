// Runs a freshly compiled object inside this process, for `fire run` on Apple
// Silicon. The helper links the standard runtimes once. If the OS refuses
// executable memory, the driver uses its regular linker.
//
//     firerun OBJECT NAME      (NAME becomes the program's argv[0])
//
// This declines anything it does not fully understand. It removes OBJECT right
// before the program starts, so an object left behind means "link it instead".
#include <stdio.h>

#if defined(__APPLE__) && defined(__arm64__)
#include <dlfcn.h>
#include <fcntl.h>
#include <libkern/OSCacheControl.h>
#include <mach-o/arm64/reloc.h>
#include <mach-o/loader.h>
#include <mach-o/nlist.h>
#include <mach-o/reloc.h>
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

typedef int (*Main)(int, char **);
enum { STUB = 16, MAX_OBJECT = 64 << 20 }; // A stub reaches any address. BL alone reaches 128 MB.

static const uint8_t *object;
static uint64_t size;

// Every offset in the file is checked before anything is read through it.
static const void *part(uint64_t offset, uint64_t count, uint64_t width) {
    if (offset > size || (width > 1 && offset % 4) || count > (size - offset) / width) return NULL;
    return object + offset;
}

static Main load(void) {
    const struct mach_header_64 *header = part(0, 1, sizeof *header);
    if (!header || header->magic != MH_MAGIC_64 || header->cputype != CPU_TYPE_ARM64 || header->filetype != MH_OBJECT) return NULL;
    const struct section_64 *text = NULL;
    const struct symtab_command *table = NULL;
    uint64_t at = sizeof *header;
    const uint64_t end = at + header->sizeofcmds;
    if (end > size) return NULL;
    for (uint32_t i = 0; i < header->ncmds; i++) {
        const struct load_command *command = part(at, 1, sizeof *command);
        if (!command || command->cmdsize < sizeof *command || command->cmdsize % 8 || command->cmdsize > end - at) return NULL;
        if (command->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *segment = part(at, 1, sizeof *segment);
            // The compiler emits code only. Anything else needs a real linker.
            if (!segment || text || command->cmdsize != sizeof *segment + sizeof *text || segment->nsects != 1) return NULL;
            text = part(at + sizeof *segment, 1, sizeof *text);
            if (!text || strncmp(text->sectname, SECT_TEXT, 16) || text->addr) return NULL;
        } else if (command->cmd == LC_SYMTAB) {
            if (table || command->cmdsize != sizeof *table) return NULL;
            table = part(at, 1, sizeof *table);
        } else if (command->cmd != LC_BUILD_VERSION && command->cmd != LC_DYSYMTAB) return NULL;
        at += command->cmdsize;
    }
    if (at != end || !text || !table || !text->size || text->size % 4 || text->offset < end) return NULL;
    const uint8_t *code = part(text->offset, text->size, 1);
    const struct nlist_64 *symbols = part(table->symoff, table->nsyms, sizeof *symbols);
    const struct relocation_info *calls = part(text->reloff, text->nreloc, sizeof *calls);
    const char *names = part(table->stroff, table->strsize, 1);
    if (!code || !symbols || !calls || !names || !table->strsize || names[table->strsize - 1]) return NULL;

    const uint64_t stubs = (text->size + STUB - 1) / STUB * STUB, total = stubs + (uint64_t)table->nsyms * STUB;
    uint8_t *memory = mmap(NULL, total, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (memory == MAP_FAILED) return NULL;
    memcpy(memory, code, text->size);
    Main entry = NULL;
    int bad = 0;
    for (uint32_t i = 0; i < table->nsyms && !bad; i++) {
        if (symbols[i].n_un.n_strx >= table->strsize || symbols[i].n_type & N_STAB) { bad = 1; break; }
        const char *name = names + symbols[i].n_un.n_strx;
        if ((symbols[i].n_type & N_TYPE) == N_UNDF) {
            void *target = *name == '_' ? dlsym(RTLD_DEFAULT, name + 1) : NULL;
            if (!target) { bad = 1; break; } // GMP, Metal maps and tool services are not in this helper.
            const uint32_t jump[] = {0x58000050, 0xd61f0200}; // ldr x16, #8; br x16
            memcpy(memory + stubs + i * (uint64_t)STUB, jump, 8);
            memcpy(memory + stubs + i * (uint64_t)STUB + 8, &target, 8);
        } else if ((symbols[i].n_type & N_TYPE) != N_SECT || symbols[i].n_sect != 1 ||
                   symbols[i].n_value >= text->size || symbols[i].n_value % 4) {
            bad = 1; // Only code in the one section can be a target.
        } else if (!strcmp(name, "_main")) entry = (Main)(void *)(memory + symbols[i].n_value);
    }
    for (uint32_t i = 0; i < text->nreloc && !bad; i++) {
        const struct relocation_info r = calls[i];
        const uint32_t place = (uint32_t)r.r_address;
        if (r.r_type != ARM64_RELOC_BRANCH26 || !r.r_extern || !r.r_pcrel || r.r_length != 2 || place % 4 ||
            place >= text->size || r.r_symbolnum >= table->nsyms) { bad = 1; break; }
        const struct nlist_64 *symbol = &symbols[r.r_symbolnum];
        const int outside = (symbol->n_type & N_TYPE) == N_UNDF;
        const int64_t target = (int64_t)(outside ? stubs + r.r_symbolnum * (uint64_t)STUB : symbol->n_value);
        uint32_t word;
        memcpy(&word, memory + place, 4);
        // An addend would be a separate relocation, so the field must be empty.
        if ((word & 0x7fffffff) != 0x14000000) { bad = 1; break; }
        word |= (uint32_t)((target - (int64_t)place) >> 2) & 0x3ffffff;
        memcpy(memory + place, &word, 4);
    }
    // The code is writable or executable, never both. A helper signed with the
    // hardened runtime is refused here and declines.
    if (bad || !entry || mprotect(memory, total, PROT_READ | PROT_EXEC)) return NULL;
    sys_icache_invalidate(memory, total);
    return entry;
}

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    const int file = open(argv[1], O_RDONLY | O_CLOEXEC);
    struct stat info;
    if (file < 0 || fstat(file, &info) || info.st_size <= 0 || info.st_size > MAX_OBJECT) return 2;
    size = (uint64_t)info.st_size;
    void *mapped = mmap(NULL, size, PROT_READ, MAP_PRIVATE, file, 0);
    close(file);
    if (mapped == MAP_FAILED) return 2;
    object = mapped;
    const Main program = load();
    munmap(mapped, size);
    if (!program || unlink(argv[1])) return 2;
    return program(1, (char *[]){argv[2], NULL});
}
#else
int main(void) { return 2; }
#endif
