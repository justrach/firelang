// Pure-C CoreML MIL protobuf & MILBlob v2 encoder for Probe B2 Static W8 SwiGLU.
#include "sys_metal_ane_mil.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

enum {
    MIL_STRING = 2, MIL_F16 = 10, MIL_I8 = 21, MIL_I32 = 23,
    ARR_F16 = 65552, BLOB_F16 = 1, BLOB_I8 = 4
};

typedef struct { uint8_t *data; size_t len, cap; bool oom; } PbBuf;
typedef struct { uint32_t count, version; uint64_t reserved[7]; } BlobHdr;
typedef struct { uint32_t sentinel, dtype; uint64_t size, offset, pad, res[4]; } BlobMeta;
typedef struct { FILE *fp; uint32_t count; uint64_t pos; bool err; } BlobWriter;
typedef struct { PbBuf desc_in, desc_out, func_in, blk_out, blk_ops; int cid; } MilProg;

_Static_assert(sizeof(BlobHdr) == 64 && sizeof(BlobMeta) == 64, "MILBlob headers must be 64B");

static void pb_init(PbBuf *b) { memset(b, 0, sizeof(*b)); }
static void pb_free(PbBuf *b) { free(b->data); memset(b, 0, sizeof(*b)); }

static void pb_append(PbBuf *b, const void *src, size_t n) {
    if (!n || b->oom) return;
    if (b->len + n > b->cap) {
        size_t ncap = b->cap ? b->cap * 2 : 256;
        while (ncap < b->len + n) ncap *= 2;
        uint8_t *p = (uint8_t *)realloc(b->data, ncap);
        if (!p) { b->oom = true; return; }
        b->data = p; b->cap = ncap;
    }
    memcpy(b->data + b->len, src, n);
    b->len += n;
}

static void pb_varint(PbBuf *b, uint64_t v) {
    uint8_t tmp[10]; size_t i = 0;
    while (v >= 0x80u) { tmp[i++] = (uint8_t)((v & 0x7Fu) | 0x80u); v >>= 7; }
    tmp[i++] = (uint8_t)v;
    pb_append(b, tmp, i);
}

static void pb_tag(PbBuf *b, uint32_t f, uint32_t wt) { pb_varint(b, ((uint64_t)f << 3) | wt); }
static void pb_u64(PbBuf *b, uint32_t f, uint64_t v) { if (v) { pb_tag(b, f, 0); pb_varint(b, v); } }
static void pb_u64_req(PbBuf *b, uint32_t f, uint64_t v) { pb_tag(b, f, 0); pb_varint(b, v); }
static void pb_bytes(PbBuf *b, uint32_t f, const void *p, size_t n) { pb_tag(b, f, 2); pb_varint(b, n); pb_append(b, p, n); }
static void pb_str(PbBuf *b, uint32_t f, const char *s) { pb_bytes(b, f, s, strlen(s)); }
static void pb_sub(PbBuf *b, uint32_t f, const PbBuf *sub) { if (sub->oom) b->oom = true; pb_bytes(b, f, sub->data, sub->len); }

static void pb_map_sub(PbBuf *b, uint32_t f, const char *k, const PbBuf *v) {
    PbBuf e; pb_init(&e); pb_str(&e, 1, k); pb_sub(&e, 2, v); pb_sub(b, f, &e); pb_free(&e);
}

static uint16_t f32_to_f16_bits(float f) {
    __fp16 h = (__fp16)f; uint16_t u = 0; memcpy(&u, &h, sizeof(u)); return u;
}

static bool blob_open(BlobWriter *bw, const char *path) {
    memset(bw, 0, sizeof(*bw));
    if (!(bw->fp = fopen(path, "wb"))) return false;
    BlobHdr hdr = {0, 2, {0}};
    if (fwrite(&hdr, 1, sizeof(hdr), bw->fp) != sizeof(hdr)) { fclose(bw->fp); bw->fp = NULL; return false; }
    bw->pos = sizeof(hdr);
    return true;
}

static uint64_t blob_add(BlobWriter *bw, uint32_t dtype, const void *data, uint64_t nbytes) {
    uint64_t pad = (64u - (bw->pos % 64u)) % 64u;
    if (pad) { uint8_t z[64] = {0}; if (fwrite(z, 1, (size_t)pad, bw->fp) != (size_t)pad) bw->err = true; bw->pos += pad; }
    uint64_t meta_off = bw->pos;
    BlobMeta m = {0xDEADBEEFu, dtype, nbytes, meta_off + sizeof(BlobMeta), 0, {0}};
    if (fwrite(&m, 1, sizeof(m), bw->fp) != sizeof(m)) bw->err = true;
    bw->pos += sizeof(m);
    if (nbytes && fwrite(data, 1, (size_t)nbytes, bw->fp) != (size_t)nbytes) bw->err = true;
    bw->pos += nbytes;
    bw->count++;
    return meta_off;
}

static bool blob_close(BlobWriter *bw) {
    if (!bw->fp) return false;
    uint64_t pad = (64u - (bw->pos % 64u)) % 64u;
    if (pad) { uint8_t z[64] = {0}; if (fwrite(z, 1, (size_t)pad, bw->fp) != (size_t)pad) bw->err = true; }
    BlobHdr hdr = {bw->count, 2, {0}};
    bool ok = !bw->err && fseek(bw->fp, 0, SEEK_SET) == 0 && fwrite(&hdr, 1, sizeof(hdr), bw->fp) == sizeof(hdr);
    if (fclose(bw->fp) != 0) ok = false;
    bw->fp = NULL;
    return ok;
}

static void enc_vtype(PbBuf *out, uint32_t dt, int rank, const int64_t *dims) {
    PbBuf tt; pb_init(&tt); pb_u64(&tt, 1, dt); pb_u64(&tt, 2, (uint64_t)rank);
    for (int i = 0; i < rank; i++) {
        PbBuf cd, d; pb_init(&cd); pb_init(&d);
        pb_u64_req(&cd, 1, (uint64_t)dims[i]); pb_sub(&d, 1, &cd); pb_sub(&tt, 3, &d);
        pb_free(&cd); pb_free(&d);
    }
    pb_sub(out, 1, &tt); pb_free(&tt);
}

static void enc_nvt(PbBuf *out, const char *name, uint32_t dt, int rank, const int64_t *dims) {
    PbBuf vt; pb_init(&vt); pb_str(out, 1, name); enc_vtype(&vt, dt, rank, dims); pb_sub(out, 2, &vt); pb_free(&vt);
}

static void enc_imm(PbBuf *out, uint32_t dt, int rank, const int64_t *dims, uint32_t tvf, const void *p, size_t n) {
    PbBuf vt, in, tv, im; pb_init(&vt); pb_init(&in); pb_init(&tv); pb_init(&im);
    enc_vtype(&vt, dt, rank, dims); pb_bytes(&in, 1, p, n); pb_sub(&tv, tvf, &in); pb_sub(&im, 1, &tv);
    pb_sub(out, 2, &vt); pb_sub(out, 3, &im);
    pb_free(&vt); pb_free(&in); pb_free(&tv); pb_free(&im);
}

static void enc_val_str(PbBuf *o, const char *s) { enc_imm(o, MIL_STRING, 0, NULL, 4, s, strlen(s)); }
static void enc_val_f16(PbBuf *o, float v) { uint16_t h = f32_to_f16_bits(v); enc_imm(o, MIL_F16, 0, NULL, 7, &h, 2); }
static void enc_val_i8(PbBuf *o, int8_t v) { enc_imm(o, MIL_I8, 0, NULL, 7, &v, 1); }

static void enc_val_i32(PbBuf *o, int rank, const int64_t *dims, const int32_t *vals, int n) {
    PbBuf pk; pb_init(&pk);
    for (int i = 0; i < n; i++) pb_varint(&pk, (uint64_t)(int64_t)vals[i]);
    enc_imm(o, MIL_I32, rank, dims, 2, pk.data, pk.len);
    pb_free(&pk);
}

static void enc_val_blob(PbBuf *o, uint32_t dt, int rank, const int64_t *dims, uint64_t off) {
    PbBuf vt, bf; pb_init(&vt); pb_init(&bf);
    enc_vtype(&vt, dt, rank, dims);
    pb_str(&bf, 1, "@model_path/weights/weight.bin"); pb_u64_req(&bf, 2, off);
    pb_sub(o, 2, &vt); pb_sub(o, 5, &bf);
    pb_free(&vt); pb_free(&bf);
}

static void enc_arg_name(PbBuf *op, const char *p, const char *var) {
    PbBuf b, a; pb_init(&b); pb_init(&a); pb_str(&b, 1, var); pb_sub(&a, 1, &b); pb_map_sub(op, 2, p, &a); pb_free(&b); pb_free(&a);
}

static void enc_arg_val(PbBuf *op, const char *p, const PbBuf *val) {
    PbBuf b, a; pb_init(&b); pb_init(&a); pb_sub(&b, 2, val); pb_sub(&a, 1, &b); pb_map_sub(op, 2, p, &a); pb_free(&b); pb_free(&a);
}

static void enc_op_meta(PbBuf *op, const char *name, uint32_t dt, int rank, const int64_t *dims) {
    PbBuf v, nvt; pb_init(&v); pb_init(&nvt);
    enc_val_str(&v, name); pb_map_sub(op, 5, "name", &v);
    enc_nvt(&nvt, name, dt, rank, dims); pb_sub(op, 3, &nvt);
    pb_free(&v); pb_free(&nvt);
}

static void mp_feat(PbBuf *dst, uint32_t f, const char *name, const int64_t dims[4]) {
    PbBuf aft, ft, fd, sp; pb_init(&aft); pb_init(&ft); pb_init(&fd); pb_init(&sp);
    for (int i = 0; i < 4; i++) pb_varint(&sp, (uint64_t)dims[i]);
    pb_bytes(&aft, 1, sp.data, sp.len); pb_u64(&aft, 2, ARR_F16);
    pb_sub(&ft, 5, &aft); pb_str(&fd, 1, name); pb_sub(&fd, 3, &ft); pb_sub(dst, f, &fd);
    pb_free(&aft); pb_free(&ft); pb_free(&fd); pb_free(&sp);
}

static void mp_const(MilProg *m, const char *out, uint32_t dt, int rank, const int64_t *dims, const PbBuf *val) {
    PbBuf op; pb_init(&op); pb_str(&op, 1, "const"); pb_map_sub(&op, 5, "val", val);
    enc_op_meta(&op, out, dt, rank, dims); pb_sub(&m->blk_ops, 3, &op); pb_free(&op);
}

static void mp_const_f16(MilProg *m, const char *o, float v) { PbBuf b; pb_init(&b); enc_val_f16(&b, v); mp_const(m, o, MIL_F16, 0, NULL, &b); pb_free(&b); }
static void mp_const_str(MilProg *m, const char *o, const char *s) { PbBuf b; pb_init(&b); enc_val_str(&b, s); mp_const(m, o, MIL_STRING, 0, NULL, &b); pb_free(&b); }
static void mp_const_i32(MilProg *m, const char *o, int32_t v) { PbBuf b; pb_init(&b); enc_val_i32(&b, 0, NULL, &v, 1); mp_const(m, o, MIL_I32, 0, NULL, &b); pb_free(&b); }
static void mp_const_i32v(MilProg *m, const char *o, const int32_t *v, int n) { int64_t d = n; PbBuf b; pb_init(&b); enc_val_i32(&b, 1, &d, v, n); mp_const(m, o, MIL_I32, 1, &d, &b); pb_free(&b); }

static void mp_dequant_w8(MilProg *m, const char *out, const int64_t dims[4], uint64_t q_off, uint64_t s_off, bool blockwise) {
    PbBuf op, vq, vs; pb_init(&op); pb_init(&vq); pb_init(&vs);
    enc_val_blob(&vq, MIL_I8, 4, dims, q_off);
    if (blockwise) {
        int64_t sd[4] = {dims[0], 1, 1, 1};
        pb_str(&op, 1, "constexpr_blockwise_shift_scale");
        enc_val_blob(&vs, MIL_F16, 4, sd, s_off);
        enc_arg_val(&op, "data", &vq); enc_arg_val(&op, "scale", &vs);
    } else {
        int64_t sd[1] = {dims[0]}; int32_t axis = 0;
        PbBuf vzp, vax; pb_init(&vzp); pb_init(&vax);
        pb_str(&op, 1, "constexpr_affine_dequantize");
        enc_val_blob(&vs, MIL_F16, 1, sd, s_off);
        enc_val_i8(&vzp, 0); enc_val_i32(&vax, 0, NULL, &axis, 1);
        pb_map_sub(&op, 5, "quantized_data", &vq); pb_map_sub(&op, 5, "scale", &vs);
        pb_map_sub(&op, 5, "zero_point", &vzp); pb_map_sub(&op, 5, "axis", &vax);
        pb_free(&vzp); pb_free(&vax);
    }
    enc_op_meta(&op, out, MIL_F16, 4, dims); pb_sub(&m->blk_ops, 3, &op);
    pb_free(&op); pb_free(&vq); pb_free(&vs);
}

static void mp_conv1x1(MilProg *m, const char *out, const char *x, const char *w, const int64_t d[4]) {
    int id = m->cid++;
    char c_st[32], c_pt[32], c_pd[32], c_dl[32], c_gr[32];
    snprintf(c_st, sizeof(c_st), "cs_%d", id); snprintf(c_pt, sizeof(c_pt), "cp_%d", id);
    snprintf(c_pd, sizeof(c_pd), "cd_%d", id); snprintf(c_dl, sizeof(c_dl), "cl_%d", id);
    snprintf(c_gr, sizeof(c_gr), "cg_%d", id);
    int32_t st[2] = {1, 1}, pd[4] = {0, 0, 0, 0}, dl[2] = {1, 1};
    mp_const_i32v(m, c_st, st, 2); mp_const_str(m, c_pt, "valid");
    mp_const_i32v(m, c_pd, pd, 4); mp_const_i32v(m, c_dl, dl, 2); mp_const_i32(m, c_gr, 1);
    PbBuf op; pb_init(&op); pb_str(&op, 1, "conv");
    enc_arg_name(&op, "x", x); enc_arg_name(&op, "weight", w);
    enc_arg_name(&op, "strides", c_st); enc_arg_name(&op, "pad_type", c_pt);
    enc_arg_name(&op, "pad", c_pd); enc_arg_name(&op, "dilations", c_dl); enc_arg_name(&op, "groups", c_gr);
    enc_op_meta(&op, out, MIL_F16, 4, d); pb_sub(&m->blk_ops, 3, &op); pb_free(&op);
}

static void mp_ew(MilProg *m, const char *ty, const char *out, const char *x, const char *y, const int64_t d[4]) {
    PbBuf op; pb_init(&op); pb_str(&op, 1, ty); enc_arg_name(&op, "x", x);
    if (y) enc_arg_name(&op, "y", y);
    enc_op_meta(&op, out, MIL_F16, 4, d); pb_sub(&m->blk_ops, 3, &op); pb_free(&op);
}

static bool mkdir_all(const char *path) {
    char tmp[1024]; size_t n = strlen(path);
    if (!n || n >= sizeof(tmp)) return false;
    memcpy(tmp, path, n + 1);
    for (size_t i = 1; i < n; i++) {
        if (tmp[i] == '/') { tmp[i] = '\0'; if (mkdir(tmp, 0755) != 0 && errno != EEXIST) return false; tmp[i] = '/'; }
    }
    return mkdir(tmp, 0755) == 0 || errno == EEXIST;
}

static bool write_exact(const char *path, const void *buf, size_t len) {
    FILE *fp = fopen(path, "wb"); if (!fp) return false;
    bool ok = (fwrite(buf, 1, len, fp) == len);
    return fclose(fp) == 0 && ok;
}

bool fire_ane_build_swiglu_w8_pkg(const char *pkg_dir, int64_t S, int64_t H, int64_t F,
                                  const void *wg_i8, const void *sg_f16, const void *wu_i8,
                                  const void *su_f16, const void *wd_i8, const void *sd_f16,
                                  bool use_blockwise, bool unscaled, bool compact_silu) {
    char p_wdir[1024], p_blob[1024], p_model[1024], p_man[1024];
    if (snprintf(p_wdir,  sizeof(p_wdir),  "%s/Data/com.apple.CoreML/weights", pkg_dir) >= (int)sizeof(p_wdir) ||
        snprintf(p_blob,  sizeof(p_blob),  "%s/Data/com.apple.CoreML/weights/weight.bin", pkg_dir) >= (int)sizeof(p_blob) ||
        snprintf(p_model, sizeof(p_model), "%s/Data/com.apple.CoreML/model.mlmodel", pkg_dir) >= (int)sizeof(p_model) ||
        snprintf(p_man,   sizeof(p_man),   "%s/Manifest.json", pkg_dir) >= (int)sizeof(p_man) ||
        !mkdir_all(p_wdir)) return false;

    BlobWriter bw;
    if (!blob_open(&bw, p_blob)) return false;

    MilProg m; memset(&m, 0, sizeof(m));
    int64_t d_x[4] = {1, H, 1, S};
    mp_feat(&m.desc_in, 1, "x", d_x);
    PbBuf nvt; pb_init(&nvt); enc_nvt(&nvt, "x", MIL_F16, 4, d_x); pb_sub(&m.func_in, 1, &nvt); pb_free(&nvt);

    if (!compact_silu) {
        uint64_t off_gq = blob_add(&bw, BLOB_I8,  wg_i8,  (uint64_t)(F * H));
        uint64_t off_gs = blob_add(&bw, BLOB_F16, sg_f16, (uint64_t)(F * 2));
        uint64_t off_uq = blob_add(&bw, BLOB_I8,  wu_i8,  (uint64_t)(F * H));
        uint64_t off_us = blob_add(&bw, BLOB_F16, su_f16, (uint64_t)(F * 2));
        uint64_t off_dq = blob_add(&bw, BLOB_I8,  wd_i8,  (uint64_t)(H * F));
        uint64_t off_ds = blob_add(&bw, BLOB_F16, sd_f16, (uint64_t)(H * 2));
        if (!blob_close(&bw)) { pb_free(&m.desc_in); pb_free(&m.func_in); return false; }

        int64_t d_h[4] = {1, F, 1, S}, d_wg[4] = {F, H, 1, 1}, d_wd[4] = {H, F, 1, 1};
        mp_dequant_w8(&m, "w_gate", d_wg, off_gq, off_gs, use_blockwise);
        mp_dequant_w8(&m, "w_up",   d_wg, off_uq, off_us, use_blockwise);
        mp_dequant_w8(&m, "w_down", d_wd, off_dq, off_ds, use_blockwise);
        mp_conv1x1(&m, "g_s", "x", "w_gate", d_h);
        mp_conv1x1(&m, "u_s", "x", "w_up",   d_h);
        mp_const_f16(&m, "c_mul", unscaled ? 0.5f : 4.0f); mp_const_f16(&m, "c_one", 1.0f);
        mp_ew(&m, "mul",  "half_g",  "g_s",    "c_mul",  d_h);
        mp_ew(&m, "tanh", "t_g",     "half_g", NULL,     d_h);
        mp_ew(&m, "add",  "one_p_t", "t_g",    "c_one",  d_h);
        mp_ew(&m, "mul",  "silu_g",  "half_g", "one_p_t", d_h);
        mp_ew(&m, "mul",  "h_s",     "silu_g", "u_s",    d_h);
        if (unscaled) {
            mp_conv1x1(&m, "y", "h_s", "w_down", d_x);
        } else {
            mp_conv1x1(&m, "y_s", "h_s", "w_down", d_x);
            mp_const_f16(&m, "c_eight", 8.0f);
            mp_ew(&m, "mul", "y", "y_s", "c_eight", d_x);
        }
    } else {
        // Compact-SiLU v2: gate-first tanh-SiLU (2.5x tighter precision than CoreML8
        // native "silu" LUT, cos=1.000000) + 2-block F split for F >= 4096 to stay
        // inside ANE 32 MB on-chip SRAM (8.5-8.75 TFLOPS across F=6144..9216).
        int n_blocks = (F >= 4096 && (F % 2) == 0) ? 2 : 1;
        int64_t f_off[2] = {0, 0}, f_len[2] = {F, 0};
        if (n_blocks == 2) {
            int64_t f0 = (F / 2) & ~255LL;
            if (f0 <= 0) f0 = F / 2;
            f_len[0] = f0;
            f_off[1] = f0;
            f_len[1] = F - f0;
        }
        const uint8_t *wg_b = (const uint8_t *)wg_i8;
        const uint8_t *sg_b = (const uint8_t *)sg_f16;
        const uint8_t *wu_b = (const uint8_t *)wu_i8;
        const uint8_t *su_b = (const uint8_t *)su_f16;
        const uint8_t *wd_b = (const uint8_t *)wd_i8;
        uint64_t o_gq[2], o_gs[2], o_uq[2], o_us[2], o_dq[2], o_ds[2];
        for (int b = 0; b < n_blocks; ++b) {
            int64_t fb = f_len[b], fo = f_off[b];
            o_gq[b] = blob_add(&bw, BLOB_I8,  wg_b + (size_t)(fo * H), (uint64_t)(fb * H));
            o_gs[b] = blob_add(&bw, BLOB_F16, sg_b + (size_t)(fo * 2), (uint64_t)(fb * 2));
            o_uq[b] = blob_add(&bw, BLOB_I8,  wu_b + (size_t)(fo * H), (uint64_t)(fb * H));
            o_us[b] = blob_add(&bw, BLOB_F16, su_b + (size_t)(fo * 2), (uint64_t)(fb * 2));
            if (n_blocks == 1) {
                o_dq[b] = blob_add(&bw, BLOB_I8, wd_i8, (uint64_t)(H * F));
            } else {
                uint8_t *wdb = (uint8_t *)malloc((size_t)(H * fb));
                if (!wdb) {
                    blob_close(&bw); pb_free(&m.desc_in); pb_free(&m.func_in); return false;
                }
                for (int64_t r = 0; r < H; ++r)
                    memcpy(wdb + (size_t)(r * fb), wd_b + (size_t)(r * F + fo), (size_t)fb);
                o_dq[b] = blob_add(&bw, BLOB_I8, wdb, (uint64_t)(H * fb));
                free(wdb);
            }
            o_ds[b] = blob_add(&bw, BLOB_F16, sd_f16, (uint64_t)(H * 2));
        }
        if (!blob_close(&bw)) { pb_free(&m.desc_in); pb_free(&m.func_in); return false; }

        mp_const_f16(&m, "c_mul", unscaled ? 0.5f : 4.0f);
        mp_const_f16(&m, "c_one", 1.0f);
        for (int b = 0; b < n_blocks; ++b) {
            int64_t fb = f_len[b];
            int64_t d_hb[4] = {1, fb, 1, S}, d_wgb[4] = {fb, H, 1, 1}, d_wdb[4] = {H, fb, 1, 1};
            char n_wg[16], n_wu[16], n_wd[16], n_g[16], n_hg[16], n_tg[16], n_op[16], n_sg[16], n_u[16], n_h[16], n_yb[16];
            snprintf(n_wg, sizeof(n_wg), "wg%d", b); snprintf(n_wu, sizeof(n_wu), "wu%d", b);
            snprintf(n_wd, sizeof(n_wd), "wd%d", b); snprintf(n_g,  sizeof(n_g),  "g%d",  b);
            snprintf(n_hg, sizeof(n_hg), "hg%d", b); snprintf(n_tg, sizeof(n_tg), "tg%d", b);
            snprintf(n_op, sizeof(n_op), "op%d", b); snprintf(n_sg, sizeof(n_sg), "sg%d", b);
            snprintf(n_u,  sizeof(n_u),  "u%d",  b); snprintf(n_h,  sizeof(n_h),  "h%d",  b);
            if (n_blocks == 1) snprintf(n_yb, sizeof(n_yb), "y");
            else snprintf(n_yb, sizeof(n_yb), "yb%d", b);

            mp_dequant_w8(&m, n_wg, d_wgb, o_gq[b], o_gs[b], use_blockwise);
            mp_conv1x1(&m, n_g, "x", n_wg, d_hb);
            mp_ew(&m, "mul",  n_hg, n_g,  "c_mul", d_hb);
            mp_ew(&m, "tanh", n_tg, n_hg, NULL,    d_hb);
            mp_ew(&m, "add",  n_op, n_tg, "c_one", d_hb);
            mp_ew(&m, "mul",  n_sg, n_hg, n_op,    d_hb);
            mp_dequant_w8(&m, n_wu, d_wgb, o_uq[b], o_us[b], use_blockwise);
            mp_conv1x1(&m, n_u, "x", n_wu, d_hb);
            mp_ew(&m, "mul", n_h, n_sg, n_u, d_hb);
            mp_dequant_w8(&m, n_wd, d_wdb, o_dq[b], o_ds[b], use_blockwise);
            mp_conv1x1(&m, n_yb, n_h, n_wd, d_x);
        }
        if (n_blocks == 2) {
            mp_ew(&m, "add", "y", "yb0", "yb1", d_x);
        }
    }
    mp_feat(&m.desc_out, 10, "y", d_x);
    pb_str(&m.blk_out, 2, "y");

    PbBuf desc, blk, fn, prog, model;
    pb_init(&desc); pb_init(&blk); pb_init(&fn); pb_init(&prog); pb_init(&model);
    pb_append(&desc, m.desc_in.data, m.desc_in.len); pb_append(&desc, m.desc_out.data, m.desc_out.len);
    pb_append(&blk, m.blk_out.data, m.blk_out.len);  pb_append(&blk, m.blk_ops.data, m.blk_ops.len);
    pb_append(&fn, m.func_in.data, m.func_in.len); pb_str(&fn, 2, "CoreML8"); pb_map_sub(&fn, 3, "CoreML8", &blk);
    pb_u64(&prog, 1, 1); pb_map_sub(&prog, 2, "main", &fn);
    pb_u64(&model, 1, 9); pb_sub(&model, 2, &desc); pb_sub(&model, 502, &prog);

    static const char kManifest[] =
        "{\n  \"fileFormatVersion\": \"1.0.0\",\n  \"itemInfoEntries\": {\n"
        "    \"558CDEBE-CD0B-4337-9145-1690F824274B\": {\"author\": \"com.apple.CoreML\", "
        "\"description\": \"CoreML Model Specification\", \"name\": \"model.mlmodel\", "
        "\"path\": \"com.apple.CoreML/model.mlmodel\"},\n"
        "    \"0D801F08-7254-42B2-B519-AEF905641C12\": {\"author\": \"com.apple.CoreML\", "
        "\"description\": \"CoreML Model Weights\", \"name\": \"weights\", "
        "\"path\": \"com.apple.CoreML/weights\"}\n  },\n"
        "  \"rootModelIdentifier\": \"558CDEBE-CD0B-4337-9145-1690F824274B\"\n}\n";

    bool ok = !model.oom && !m.blk_ops.oom && write_exact(p_model, model.data, model.len) &&
              write_exact(p_man, kManifest, sizeof(kManifest) - 1);
    pb_free(&desc); pb_free(&blk); pb_free(&fn); pb_free(&prog); pb_free(&model);
    pb_free(&m.desc_in); pb_free(&m.desc_out); pb_free(&m.func_in); pb_free(&m.blk_out); pb_free(&m.blk_ops);
    return ok;
}
