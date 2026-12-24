#pragma once
#include <stdint.h>

typedef struct { const uint8_t *data; uint64_t length; } Word;

// One interior anti-diagonal. The six slices live only for this call and
// have n elements. Only dst is exclusive. Write all n, including SIMD tails.
typedef void (*Sweep)(uint16_t *dst, const uint16_t *diag, const uint16_t *above,
                      const uint16_t *left, const uint8_t *column, const uint8_t *row,
                      uint64_t n);

// One interior cell, evaluated left to right, top to bottom, at full width.
typedef uint64_t (*Cell)(uint64_t diagonal, uint64_t above, uint64_t left,
                         uint64_t colbyte, uint64_t rowbyte);

// Benchmark ABI: 2..88 words of 0..750 ASCII bytes. Enumerate i < j (ordered=0)
// or all i != j (ordered=1) in input order. NULL sweep requests *only* Metal,
// after fire_metal_init. Free the returned array; NULL means failure. CPU
// sweeps stay on the caller's core, so timings match single-threaded kernels.
uint64_t *fire_grid_run(const Word *words, uint64_t count, uint64_t ordered, Sweep sweep);

// Same pair order and ownership. The shorter word supplies columns (first
// on ties). The top row and left column count up from zero. Cell is required.
uint64_t *fire_matrix_run(const Word *words, uint64_t count, uint64_t ordered, Cell cell);

// Checked program ABI. Each length precedes its NUL-terminated ASCII bytes,
// with the next length aligned to a uint32_t boundary.
void fire_distances(const uint32_t *data, uint64_t count, uint64_t sum, uint64_t ordered,
                    Sweep scalar, Sweep vector, const char *shader, const char *name);

void fire_distances_cell(const uint32_t *data, uint64_t count, uint64_t sum, uint64_t ordered,
                         Cell cell, const char *name);

#ifndef FIRE_GRID_CPU_ONLY
// Synchronous bridge: the job indices in out are replaced with results.
int fire_metal_init(const char *shader);
uint64_t fire_metal_run(const Word *words, uint64_t count, uint64_t *out, uint64_t total);
#endif
