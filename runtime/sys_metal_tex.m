// Thin Metal texture shim: allocation, upload, binding and release.
#include "sys_metal_internal.h"

// Bytes per texel, or 0 for a format that is not supported. A format is the
// value of an MTLPixelFormat. Upload, mipmaps and texture2d<float> work for
// all of these.
static uint64_t texel_bytes(uint64_t format) {
    switch (format) {
        case MTLPixelFormatR8Unorm: return 1;
        case MTLPixelFormatR16Unorm: case MTLPixelFormatR16Float: case MTLPixelFormatRG8Unorm: return 2;
        case MTLPixelFormatR32Float: case MTLPixelFormatRG16Unorm: case MTLPixelFormatRG16Float: return 4;
        case MTLPixelFormatRGBA8Unorm: case MTLPixelFormatRGBA8Unorm_sRGB: return 4;
        // Three components in one 32-bit word.
        case MTLPixelFormatRG11B10Float: case MTLPixelFormatRGB9E5Float: return 4;
        case MTLPixelFormatRG32Float: case MTLPixelFormatRGBA16Unorm: case MTLPixelFormatRGBA16Float: return 8;
        case MTLPixelFormatRGBA32Float: return 16;
        default: return 0;
    }
}

static BOOL is_float32(uint64_t format) {
    return format == MTLPixelFormatR32Float || format == MTLPixelFormatRG32Float || format == MTLPixelFormatRGBA32Float;
}

uint64_t fire_sys_metal_tex_alloc(uint64_t ctx, uint64_t w, uint64_t h, uint64_t format) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c) return 0;
            if (!texel_bytes(format)) {
                fire_metal_set_errf("Unsupported Metal texture format %llu", (unsigned long long)format);
                return 0;
            }
            // Metal aborts the program on a texture that is larger than this.
            uint64_t max = [c->device supportsFamily:MTLGPUFamilyApple10] ? 32768 : 16384;
            if (w == 0 || h == 0 || w > max || h > max) {
                fire_metal_set_errf("Metal texture sides must be 1 to %llu", (unsigned long long)max);
                return 0;
            }
            int slot = 0;
            for (int i = 1; i < FIRE_METAL_MAX_TEXS; ++i) { if (!c->texs[i]) { slot = i; break; } }
            if (!slot) { fire_metal_set_err("Metal texture table full"); return 0; }
            // Making mipmaps takes filtering, which is optional for 32-bit floats.
            BOOL mips = !is_float32(format) || c->device.supports32BitFloatFiltering;
            MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:(MTLPixelFormat)format
                                                                                          width:(NSUInteger)w
                                                                                         height:(NSUInteger)h
                                                                                      mipmapped:mips];
            td.storageMode = MTLStorageModeShared;
            td.usage = MTLTextureUsageShaderRead;
            id<MTLTexture> tex = [c->device newTextureWithDescriptor:td];
            if (!tex) { fire_metal_set_err("newTextureWithDescriptor failed"); return 0; }
            c->texs[slot] = tex;
            fire_metal_track(c, tex);
            return (uint64_t)slot;
        }
    }
    return 0;
}

uint64_t fire_sys_metal_tex_alloc_rgba8(uint64_t ctx, uint64_t w, uint64_t h) {
    return fire_sys_metal_tex_alloc(ctx, w, h, MTLPixelFormatRGBA8Unorm_sRGB);
}

uint64_t fire_sys_metal_tex_upload(uint64_t ctx, uint64_t tex_h, uint64_t src_h, uint64_t src_off, uint64_t bytes) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c || tex_h == 0 || tex_h >= FIRE_METAL_MAX_TEXS || !c->texs[tex_h]) return 0;
            id<MTLTexture> tex = c->texs[tex_h];
            uint64_t row = tex.width * texel_bytes(tex.pixelFormat), need = row * tex.height;
            if (bytes != need) {
                fire_metal_set_errf("Metal texture upload needs %llu bytes, got %llu", (unsigned long long)need, (unsigned long long)bytes);
                return 0;
            }
            const void *src = fire_sys_store_ptr(src_h, src_off, need, 0);
            // The mipmaps of an earlier upload may still be reading level 0.
            if (!fire_metal_wait(c, c->tex_mips[tex_h])) return 0;
            [tex replaceRegion:MTLRegionMake2D(0, 0, tex.width, tex.height)
                   mipmapLevel:0 withBytes:src bytesPerRow:(NSUInteger)row];
            if (tex.mipmapLevelCount > 1) {
                if (!fire_metal_begin(c, FIRE_WORK_BUILD)) return 0;
                [c->encoder generateMipmapsForTexture:tex];
                c->tex_mips[tex_h] = fire_metal_newest(c);
            }
            return 1;
        }
    }
    return 0;
}

// The same, except that the two RGBA8 formats ignore bytes after the first four per texel.
uint64_t fire_sys_metal_tex_upload_rgba8(uint64_t ctx, uint64_t tex_h, uint64_t src_h, uint64_t src_off, uint64_t bytes) {
    if (@available(macOS 26.0, *)) {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        if (!c || tex_h == 0 || tex_h >= FIRE_METAL_MAX_TEXS || !c->texs[tex_h]) return 0;
        id<MTLTexture> tex = c->texs[tex_h];
        BOOL rgba8 = tex.pixelFormat == MTLPixelFormatRGBA8Unorm || tex.pixelFormat == MTLPixelFormatRGBA8Unorm_sRGB;
        uint64_t need = 4ull * tex.width * tex.height;
        if (rgba8 && bytes > need) bytes = need;
    }
    return fire_sys_metal_tex_upload(ctx, tex_h, src_h, src_off, bytes);
}

uint64_t fire_sys_metal_set_tex(uint64_t ctx, uint64_t slot, uint64_t tex_h) {
    if (slot >= FIRE_METAL_TEX_SLOTS) fire_sys_fatal("Metal texture slot >= 8");
    if (@available(macOS 26.0, *)) {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        if (!c || tex_h == 0 || tex_h >= FIRE_METAL_MAX_TEXS || !c->texs[tex_h]) return 0;
        MTLResourceID tid = c->texs[tex_h].gpuResourceID;
        if (c->bound_tex_ids[slot] != tid._impl) {
            c->bound_tex_ids[slot] = tid._impl;
            [c->arg_table setTexture:tid atIndex:(NSUInteger)slot];
        }
        return 1;
    }
    return 0;
}

// The id a shader reads as a texture2d<float> from any buffer. The residency
// set already covers the texture, so it needs no binding.
uint64_t fire_sys_metal_tex_id(uint64_t ctx, uint64_t tex_h) {
    if (@available(macOS 26.0, *)) {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        if (!c || tex_h == 0 || tex_h >= FIRE_METAL_MAX_TEXS || !c->texs[tex_h]) return 0;
        return c->texs[tex_h].gpuResourceID._impl;
    }
    return 0;
}

uint64_t fire_sys_metal_tex_free(uint64_t ctx, uint64_t tex_h) {
    if (@available(macOS 26.0, *)) {
        @autoreleasepool {
            FireMetalCtx *c = fire_metal_get_ctx(ctx);
            if (!c || tex_h == 0 || tex_h >= FIRE_METAL_MAX_TEXS || !c->texs[tex_h]) return 0;
            if (!fire_metal_before_free(c)) return 0;
            id<MTLTexture> tex = c->texs[tex_h];
            MTLResourceID tid = tex.gpuResourceID;
            for (int i = 0; i < FIRE_METAL_TEX_SLOTS; ++i) { if (c->bound_tex_ids[i] == tid._impl) c->bound_tex_ids[i] = 0; }
            fire_metal_retire(c, tex);
            c->texs[tex_h] = nil; c->tex_mips[tex_h] = 0;
            return 1;
        }
    }
    return 0;
}
