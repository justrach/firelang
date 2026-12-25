#ifndef FIRE_SYS_SERVICES_H
#define FIRE_SYS_SERVICES_H

#include <stddef.h>
#include <stdint.h>
#include "heap.h"

#ifdef __cplusplus
extern "C" {
#endif

// Internal bounds-checked accessors shared across thin runtime shims.
void fire_sys_fatal(const char *reason) __attribute__((noreturn));
void *fire_sys_store_ptr(uint64_t h, uint64_t off, uint64_t len, int need_write);
int fire_sys_store_cstr(uint64_t h, uint64_t off, uint64_t len, char *out, size_t cap);
uint64_t fire_sys_store_register_owned(void *ptr, uint64_t len);
void fire_sys_check_view(const FireBuffer *v);
const void *fire_sys_mmap_raw(uint64_t mm, uint64_t *out_len, uint64_t *out_map_len);

// ---- F32 (thin IEEE-754 libm + Store parser; f16Bits in pure Fire) ----
uint64_t fire_sys_f32_rsqrt_bits(uint64_t u32_val);
uint64_t fire_sys_f32_rsqrt_prod_bits(uint64_t a, uint64_t b);
uint64_t fire_sys_f32_parse_store_bits(uint64_t h, uint64_t off, uint64_t len);
uint64_t fire_sys_f32_add(uint64_t a, uint64_t b);
uint64_t fire_sys_f32_sub(uint64_t a, uint64_t b);
uint64_t fire_sys_f32_mul(uint64_t a, uint64_t b);
uint64_t fire_sys_f32_div(uint64_t a, uint64_t b);
uint64_t fire_sys_f32_sqrt(uint64_t a);
uint64_t fire_sys_f32_sin(uint64_t a);
uint64_t fire_sys_f32_cos(uint64_t a);
uint64_t fire_sys_f32_tan(uint64_t a);
uint64_t fire_sys_f32_atan2(uint64_t y, uint64_t x);
uint64_t fire_sys_f32_acos(uint64_t a);
uint64_t fire_sys_f32_pow(uint64_t a, uint64_t b);
uint64_t fire_sys_f32_exp(uint64_t a);
uint64_t fire_sys_f32_log(uint64_t a);
uint64_t fire_sys_f32_floor(uint64_t a);
uint64_t fire_sys_f32_abs(uint64_t a);
uint64_t fire_sys_f32_neg(uint64_t a);
uint64_t fire_sys_f32_min(uint64_t a, uint64_t b);
uint64_t fire_sys_f32_max(uint64_t a, uint64_t b);
uint64_t fire_sys_f32_lt(uint64_t a, uint64_t b);
uint64_t fire_sys_f32_le(uint64_t a, uint64_t b);
uint64_t fire_sys_f32_from_i64(uint64_t v);
uint64_t fire_sys_f32_from_u64(uint64_t v);
uint64_t fire_sys_f32_to_i64(uint64_t a);
uint64_t fire_sys_f32_to_u64(uint64_t a);
uint64_t fire_sys_f32_format_store(uint64_t a);
uint64_t fire_sys_f32_to_f16_bits(uint64_t a);
uint64_t fire_sys_f32_to_bf16_bits(uint64_t a);

// ---- CLI ----
uint64_t fire_sys_cli_arg_store(uint64_t idx);

// ---- Clock ----
uint64_t fire_sys_clock_ns(void);

// ---- Console ----
uint64_t fire_sys_console_write_store(uint64_t fd, uint64_t h, uint64_t off, uint64_t len);
uint64_t fire_sys_console_write_view(uint64_t fd, const FireBuffer *v);
uint64_t fire_sys_console_exit(uint64_t code);
uint64_t fire_sys_console_read_line_store(uint64_t max_bytes);
uint64_t fire_sys_console_flush(void);

// ---- Store (bounds-checked byte/word handle table; codecs in pure Fire) ----
uint64_t fire_sys_store_lit(uint64_t ptr_u64, uint64_t len);
uint64_t fire_sys_store_alloc(uint64_t bytes);
uint64_t fire_sys_store_free(uint64_t h);
uint64_t fire_sys_store_len(uint64_t h);
uint64_t fire_sys_store_u8(uint64_t h, uint64_t off);
uint64_t fire_sys_store_set_u8(uint64_t h, uint64_t off, uint64_t val);
uint64_t fire_sys_store_u16(uint64_t h, uint64_t off);
uint64_t fire_sys_store_set_u16(uint64_t h, uint64_t off, uint64_t val);
uint64_t fire_sys_store_u32(uint64_t h, uint64_t off);
uint64_t fire_sys_store_set_u32(uint64_t h, uint64_t off, uint64_t val);
uint64_t fire_sys_store_u64(uint64_t h, uint64_t off);
uint64_t fire_sys_store_set_u64(uint64_t h, uint64_t off, uint64_t val);
uint64_t fire_sys_store_word(uint64_t h, uint64_t idx);
uint64_t fire_sys_store_set_word(uint64_t h, uint64_t idx, uint64_t val);
uint64_t fire_sys_store_word32(uint64_t h, uint64_t idx);
uint64_t fire_sys_store_set_word32(uint64_t h, uint64_t idx, uint64_t val);
uint64_t fire_sys_store_copy(uint64_t dst_h, uint64_t dst_off, uint64_t src_h, uint64_t src_off, uint64_t n);
uint64_t fire_sys_store_cmp(uint64_t ah, uint64_t aoff, uint64_t bh, uint64_t boff, uint64_t n);
uint64_t fire_sys_store_from_view(const FireBuffer *v);
uint64_t fire_sys_store_cmp_view(uint64_t h, uint64_t off, uint64_t n, const FireBuffer *v);
uint64_t fire_sys_store_copy_view(uint64_t h, uint64_t off, const FireBuffer *v);
uint64_t fire_sys_store_crc32(uint64_t h, uint64_t off, uint64_t len);
uint64_t fire_sys_store_adler32(uint64_t h, uint64_t off, uint64_t len);
uint64_t fire_sys_store_base64(uint64_t h, uint64_t off, uint64_t len);
uint64_t fire_sys_store_base64_decode(uint64_t h, uint64_t off, uint64_t len);
uint64_t fire_sys_store_fnv1a64(uint64_t h, uint64_t off, uint64_t len);

// ---- Files & Disk ----
uint64_t fire_sys_mmap_open(uint64_t path_h, uint64_t path_off, uint64_t path_len);
uint64_t fire_sys_mmap_len(uint64_t mm);
uint64_t fire_sys_mmap_copy(uint64_t mm, uint64_t mm_off, uint64_t dst_h, uint64_t dst_off, uint64_t n);
uint64_t fire_sys_mmap_u64(uint64_t mm, uint64_t mm_off);
uint64_t fire_sys_mmap_close(uint64_t mm);
uint64_t fire_sys_read_store(uint64_t path_h, uint64_t path_off, uint64_t path_len);
uint64_t fire_sys_file_exists(uint64_t path_h, uint64_t path_off, uint64_t path_len);
uint64_t fire_sys_decode_image_store(uint64_t path_h, uint64_t path_off, uint64_t path_len);
uint64_t fire_sys_store_decode_image(uint64_t h, uint64_t off, uint64_t len);
uint64_t fire_sys_file_open_write(uint64_t path_h, uint64_t path_off, uint64_t path_len);
uint64_t fire_sys_file_write_store(uint64_t fh, uint64_t h, uint64_t off, uint64_t len);
uint64_t fire_sys_file_close_write(uint64_t fh);
uint64_t fire_sys_dir_mkdirs(uint64_t path_h, uint64_t path_off, uint64_t path_len);

// ---- Metal 3 + Metal 4 (macOS Apple Silicon) ----
uint64_t fire_sys_metal_open(void);
uint64_t fire_sys_metal_load_lib(uint64_t ctx, uint64_t path_h, uint64_t path_off, uint64_t path_len, uint64_t ver);
uint64_t fire_sys_metal_pipeline(uint64_t ctx, uint64_t lib_h, uint64_t name_h, uint64_t name_off, uint64_t name_len);
uint64_t fire_sys_metal_alloc(uint64_t ctx, uint64_t bytes);
uint64_t fire_sys_metal_alloc_private(uint64_t ctx, uint64_t bytes);
uint64_t fire_sys_metal_mmap_buf(uint64_t ctx, uint64_t mm);
uint64_t fire_sys_metal_zero(uint64_t ctx, uint64_t buf_h, uint64_t off, uint64_t bytes);
uint64_t fire_sys_metal_copy_buf(uint64_t ctx, uint64_t dst_h, uint64_t dst_off, uint64_t src_h, uint64_t src_off, uint64_t bytes);
uint64_t fire_sys_metal_write_u32(uint64_t ctx, uint64_t buf_h, uint64_t off, uint64_t val);
uint64_t fire_sys_metal_write_u64(uint64_t ctx, uint64_t buf_h, uint64_t off, uint64_t val);
uint64_t fire_sys_metal_read_u32(uint64_t ctx, uint64_t buf_h, uint64_t off);
uint64_t fire_sys_metal_upload(uint64_t ctx, uint64_t buf_h, uint64_t buf_off, uint64_t src_h, uint64_t src_off, uint64_t bytes);
uint64_t fire_sys_metal_download(uint64_t ctx, uint64_t dst_h, uint64_t dst_off, uint64_t buf_h, uint64_t buf_off, uint64_t bytes);
uint64_t fire_sys_metal_set_buf(uint64_t ctx, uint64_t slot, uint64_t buf_h, uint64_t off);
uint64_t fire_sys_metal_set_param(uint64_t ctx, uint64_t idx, uint64_t val);
uint64_t fire_sys_metal_set_params(uint64_t ctx, uint64_t store_h, uint64_t byte_off, uint64_t byte_len);
uint64_t fire_sys_metal_dispatch(uint64_t ctx, uint64_t pso_h, uint64_t gx, uint64_t gy, uint64_t gz, uint64_t tx, uint64_t ty, uint64_t tz);
uint64_t fire_sys_metal_dispatch_indirect(uint64_t ctx, uint64_t pso_h, uint64_t ind_buf, uint64_t ind_off, uint64_t tx, uint64_t ty, uint64_t tz);
uint64_t fire_sys_metal_barrier(uint64_t ctx);
uint64_t fire_sys_metal_sync(uint64_t ctx);
uint64_t fire_sys_metal_stat(uint64_t ctx, uint64_t which);
uint64_t fire_sys_metal_close(uint64_t ctx);
uint64_t fire_sys_metal_error_store(void);
uint64_t fire_sys_metal_info(uint64_t ctx, uint64_t which);
uint64_t fire_sys_metal_device_name_store(uint64_t ctx);
uint64_t fire_sys_metal_free_buf(uint64_t ctx, uint64_t buf_h);
uint64_t fire_sys_metal_buf_gpu_addr(uint64_t ctx, uint64_t buf_h);
uint64_t fire_sys_metal_tex_alloc_rgba8(uint64_t ctx, uint64_t w, uint64_t h);
uint64_t fire_sys_metal_tex_upload_rgba8(uint64_t ctx, uint64_t tex_h, uint64_t src_h, uint64_t src_off, uint64_t bytes);
uint64_t fire_sys_metal_set_tex(uint64_t ctx, uint64_t slot, uint64_t tex_h);
uint64_t fire_sys_metal_tex_free(uint64_t ctx, uint64_t tex_h);
uint64_t fire_sys_metal_accel_build_triangles(uint64_t ctx, uint64_t vert_buf, uint64_t vert_stride, uint64_t idx_buf, uint64_t tri_count);
uint64_t fire_sys_metal_accel_build_instances(uint64_t ctx, uint64_t inst_buf, uint64_t inst_count, uint64_t blas_store, uint64_t blas_count);
uint64_t fire_sys_metal_set_accel(uint64_t ctx, uint64_t slot, uint64_t accel_h);
uint64_t fire_sys_metal_accel_free(uint64_t ctx, uint64_t accel_h);
uint64_t fire_sys_metal_tex_id(uint64_t ctx, uint64_t tex_h);
uint64_t fire_sys_metal_accel_id(uint64_t ctx, uint64_t accel_h);
uint64_t fire_sys_metal_tex_alloc(uint64_t ctx, uint64_t w, uint64_t h, uint64_t format);
uint64_t fire_sys_metal_tex_upload(uint64_t ctx, uint64_t tex_h, uint64_t src_h, uint64_t src_off, uint64_t bytes);
uint64_t fire_sys_metal_dyn_build(uint64_t ctx, uint64_t store, uint64_t off);
uint64_t fire_sys_metal_dyn_update(uint64_t ctx, uint64_t accel_h, uint64_t store, uint64_t off, uint64_t rebuild);
uint64_t fire_sys_metal_alloc_fast(uint64_t ctx, uint64_t bytes);
uint64_t fire_sys_metal_exec_batch(uint64_t ctx, uint64_t store_h, uint64_t byte_off, uint64_t cmd_count);
uint64_t fire_sys_metal_ane_load(uint64_t ctx, uint64_t spec_h, uint64_t spec_off, uint64_t spec_len);
uint64_t fire_sys_metal_ane_alloc_buf(uint64_t ctx, uint64_t width, uint64_t height, uint64_t dtype);
uint64_t fire_sys_metal_ane_submit(uint64_t ctx, uint64_t ane_h, uint64_t bind_store, uint64_t bind_off, uint64_t bind_count, uint64_t wait_gpu);
uint64_t fire_sys_metal_ane_wait(uint64_t ctx, uint64_t job_h, uint64_t mode);
uint64_t fire_sys_metal_ane_free(uint64_t ctx, uint64_t ane_h);

#ifdef __cplusplus
}
#endif

#endif
