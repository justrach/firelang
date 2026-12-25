// Bounds-checked ImageIO / CoreGraphics decoder returning [u32 w, u32 h, rgba8...].
#import <CoreFoundation/CoreFoundation.h>
#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#include "sys_services.h"

#include <limits.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

static uint64_t decode_cg_image_source(CGImageSourceRef src) {
    CGImageRef img = CGImageSourceCreateImageAtIndex(src, 0, NULL);
    CFRelease(src);
    if (!img) return 0;

    size_t w = CGImageGetWidth(img);
    size_t h = CGImageGetHeight(img);
    if (w == 0 || h == 0) {
        CGImageRelease(img);
        return 0;
    }
    const size_t max_side = 8192u;
    size_t longest = w > h ? w : h;
    if (longest > max_side) {
        w = (w * max_side) / longest;
        h = (h * max_side) / longest;
        if (w == 0) w = 1;
        if (h == 0) h = 1;
    }
    if (w > SIZE_MAX / h / 4u) {
        CGImageRelease(img);
        return 0;
    }
    size_t pix_bytes = w * h * 4u;
    uint8_t *out = (uint8_t *)calloc(1, 8u + pix_bytes);
    if (!out) {
        CGImageRelease(img);
        return 0;
    }
    uint32_t w32 = (uint32_t)w;
    uint32_t h32 = (uint32_t)h;
    memcpy(out, &w32, 4);
    memcpy(out + 4, &h32, 4);

    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    if (!cs) cs = CGColorSpaceCreateDeviceRGB();
    CGContextRef ctx = CGBitmapContextCreate(
        out + 8u,
        w,
        h,
        8,
        w * 4u,
        cs,
        (uint32_t)kCGImageAlphaPremultipliedLast | (uint32_t)kCGBitmapByteOrder32Big
    );
    if (cs) CGColorSpaceRelease(cs);
    if (!ctx) {
        free(out);
        CGImageRelease(img);
        return 0;
    }
    CGContextSetBlendMode(ctx, kCGBlendModeCopy);
    CGContextDrawImage(ctx, CGRectMake(0.0, 0.0, (CGFloat)w, (CGFloat)h), img);
    CGContextRelease(ctx);
    CGImageRelease(img);

    uint8_t *px = out + 8u;
    size_t n = w * h;
    for (size_t i = 0; i < n; ++i) {
        uint8_t a = px[i * 4u + 3u];
        if (a > 0u && a < 255u) {
            for (size_t c = 0; c < 3u; ++c) {
                uint32_t v = ((uint32_t)px[i * 4u + c] * 255u + (uint32_t)(a / 2u)) / (uint32_t)a;
                px[i * 4u + c] = (uint8_t)(v > 255u ? 255u : v);
            }
        }
    }
    return fire_sys_store_register_owned(out, (uint64_t)(8u + pix_bytes));
}

uint64_t fire_sys_decode_image_store(uint64_t path_h, uint64_t path_off, uint64_t path_len) {
    @autoreleasepool {
        char path[4096];
        if (!fire_sys_store_cstr(path_h, path_off, path_len, path, sizeof(path))) return 0;
        NSString *nsPath = [NSString stringWithUTF8String:path];
        if (!nsPath) return 0;
        NSURL *url = [NSURL fileURLWithPath:nsPath];
        if (!url) return 0;
        CGImageSourceRef src = CGImageSourceCreateWithURL((__bridge CFURLRef)url, NULL);
        if (!src) return 0;
        return decode_cg_image_source(src);
    }
}

uint64_t fire_sys_store_decode_image(uint64_t h, uint64_t off, uint64_t len) {
    @autoreleasepool {
        if (len == 0 || len > (uint64_t)LONG_MAX) return 0;
        const uint8_t *p = (const uint8_t *)fire_sys_store_ptr(h, off, len, 0);
        CFDataRef data = CFDataCreate(kCFAllocatorDefault, p, (CFIndex)len);
        if (!data) return 0;
        CGImageSourceRef src = CGImageSourceCreateWithData(data, NULL);
        CFRelease(data);
        if (!src) return 0;
        return decode_cg_image_source(src);
    }
}
