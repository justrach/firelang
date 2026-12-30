// Public CoreML + IOSurface + Metal 4 ANE offload runtime (100% public Apple APIs).
#import <CoreML/CoreML.h>
#import <CoreML/MLComputePlan.h>
#import <CoreVideo/CoreVideo.h>
#import <IOSurface/IOSurface.h>
#include <CommonCrypto/CommonDigest.h>
#include <errno.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "sys_metal_ane_mil.h"
#include "sys_metal_internal.h"

enum {
    FIRE_ANE_MAX_MODELS = 256,
    FIRE_ANE_MAX_JOBS = 4096,
    FIRE_ANE_MAX_BINDS = 32,
    FIRE_ANE_PRELOAD_WORKERS = 8
};

typedef struct {
    uint32_t in_buf_h;
    uint32_t out_buf_h;
    MLMultiArray *in_arr;
    MLMultiArray *out_arr;
    MLDictionaryFeatureProvider *in_prov;
    MLPredictionOptions *opts;
} FireAneBindCache;

typedef struct {
    MLModel *model;
    NSArray<NSString *> *in_names, *out_names;
    NSArray<NSArray<NSNumber *> *> *in_shapes, *out_shapes;
    NSString *temp_path;
    FireAneBindCache bind_cache[2];
    uint8_t bind_cache_next;
} FireAneModel;

typedef struct {
    dev_t dev;
    ino_t ino;
    struct timespec mtime;
    off_t size;
} FireAneFileStamp;

typedef struct {
    int valid;
    int has_weights;
    int has_digest;
    FireAneFileStamp dir;
    FireAneFileStamp cd;
    FireAneFileStamp mil;
    FireAneFileStamp weights;
    uint8_t digest[CC_SHA256_DIGEST_LENGTH];
} FireAneArtifactStamp;

typedef struct {
    uint64_t key;
    NSString *path;
    FireAneModel model;
    int verified;
    int verify_failed;
    char err[512];
} FireAnePreloadEntry;

typedef struct {
    uint64_t key;
    NSString *path;
    NSString *resolved_dir;
    NSURL *url;
    FireAneModel model;
    FireAneArtifactStamp stamp;
    int ok;
    int verified;
    char err[512];
} FireAnePreloadSlot;

typedef struct {
    CVPixelBufferRef pb;
    MLMultiArray *arr;
    NSArray<NSNumber *> *shape;
    uint64_t width, height;
    uint32_t dtype;
} FireAneBuf;

typedef struct {
    uint64_t seq, ane_h;
    dispatch_semaphore_t sem;
    _Atomic uint64_t done_seq; // written only on ane_queue upon completion
    int waited, ok;
    char err[512];
} FireAneJob;

typedef struct API_AVAILABLE(macos(26.0)) {
    dispatch_queue_t ane_queue;
    MTLSharedEventListener *ev_listener;
    id<MTLSharedEvent> done_event;
    uint64_t job_seq, contiguous_done, tmp_counter;
    FireAneModel models[FIRE_ANE_MAX_MODELS];
    FireAnePreloadEntry preloads[FIRE_ANE_MAX_MODELS];
    int preload_cnt;
    FireAneBuf bufs[FIRE_METAL_MAX_BUFS];
    FireAneJob jobs[FIRE_ANE_MAX_JOBS];
} FireAneState API_AVAILABLE(macos(26.0));

static int drain_job(FireAneJob *job) {
    if (!job || !job->seq || job->waited) return 1;
    if (dispatch_semaphore_wait(job->sem, dispatch_time(DISPATCH_TIME_NOW, 120LL * NSEC_PER_SEC)) != 0) {
        fire_metal_set_err("ANE job wait timed out"); return 0;
    }
    job->waited = 1;
    return 1;
}

static void clear_model_bind_cache(FireAneModel *m) {
    for (int i = 0; i < 2; ++i) {
        m->bind_cache[i].in_buf_h = 0;
        m->bind_cache[i].out_buf_h = 0;
        m->bind_cache[i].in_arr = nil;
        m->bind_cache[i].out_arr = nil;
        m->bind_cache[i].in_prov = nil;
        m->bind_cache[i].opts = nil;
    }
    m->bind_cache_next = 0;
}

static void invalidate_bind_cache_for_buf(FireAneState *st, uint32_t buf_h) API_AVAILABLE(macos(26.0)) {
    if (!st || !buf_h) return;
    for (int i = 1; i < FIRE_ANE_MAX_MODELS; ++i) {
        FireAneModel *m = &st->models[i];
        if (!m->model) continue;
        for (int k = 0; k < 2; ++k) {
            if (m->bind_cache[k].in_buf_h == buf_h || m->bind_cache[k].out_buf_h == buf_h) {
                m->bind_cache[k].in_buf_h = 0;
                m->bind_cache[k].out_buf_h = 0;
                m->bind_cache[k].in_arr = nil;
                m->bind_cache[k].out_arr = nil;
                m->bind_cache[k].in_prov = nil;
                m->bind_cache[k].opts = nil;
            }
        }
    }
}

static void release_buf_slot(FireAneBuf *b) {
    if (!b->pb) return;
    b->arr = nil; b->shape = nil; CVPixelBufferRelease(b->pb); b->pb = NULL;
}
static void release_model_slot(FireAneModel *m) {
    clear_model_bind_cache(m);
    m->model = nil; m->in_names = nil; m->in_shapes = nil; m->out_names = nil; m->out_shapes = nil;
    if (m->temp_path) { [[NSFileManager defaultManager] removeItemAtPath:m->temp_path error:nil]; m->temp_path = nil; }
}

static void clear_preloads(FireAneState *st) API_AVAILABLE(macos(26.0)) {
    int cnt = st->preload_cnt;
    if (cnt > FIRE_ANE_MAX_MODELS) cnt = FIRE_ANE_MAX_MODELS;
    for (int i = 0; i < cnt; ++i) {
        release_model_slot(&st->preloads[i].model);
        st->preloads[i].path = nil;
        st->preloads[i].key = 0;
        st->preloads[i].verified = 0;
        st->preloads[i].verify_failed = 0;
        st->preloads[i].err[0] = '\0';
    }
    st->preload_cnt = 0;
}

static void invalidate_preloads_for_key(FireAneState *st, uint64_t key, NSString *cPath) API_AVAILABLE(macos(26.0)) {
    if (!st || st->preload_cnt <= 0) return;
    int cnt = st->preload_cnt;
    if (cnt > FIRE_ANE_MAX_MODELS) cnt = FIRE_ANE_MAX_MODELS;
    for (int i = 0; i < cnt; ++i) {
        if (!st->preloads[i].model.model && !st->preloads[i].verify_failed) continue;
        int key_match = (st->preloads[i].key == key);
        int path_match = (cPath && st->preloads[i].path && [st->preloads[i].path isEqualToString:cPath]);
        if (key_match || path_match) {
            release_model_slot(&st->preloads[i].model);
            st->preloads[i].path = nil;
            st->preloads[i].key = 0;
            st->preloads[i].verified = 0;
            st->preloads[i].verify_failed = 0;
            st->preloads[i].err[0] = '\0';
        }
    }
}

static void ane_cleanup_cb(void *raw, uint64_t buf_h) {
    if (!raw) return;
    if (@available(macOS 26.0, *)) { @autoreleasepool {
        FireAneState *st = (FireAneState *)raw;
        if (buf_h != 0) {
            if (buf_h < FIRE_METAL_MAX_BUFS && st->bufs[buf_h].pb) {
                for (int i = 0; i < FIRE_ANE_MAX_JOBS; ++i)
                    if (st->jobs[i].seq && !st->jobs[i].waited) drain_job(&st->jobs[i]);
                invalidate_bind_cache_for_buf(st, (uint32_t)buf_h);
                release_buf_slot(&st->bufs[buf_h]);
            }
            return;
        }
        for (int i = 0; i < FIRE_ANE_MAX_JOBS; ++i) { if (st->jobs[i].seq && !st->jobs[i].waited) drain_job(&st->jobs[i]); st->jobs[i].sem = nil; }
        clear_preloads(st);
        for (int i = 1; i < FIRE_ANE_MAX_MODELS; ++i) release_model_slot(&st->models[i]);
        for (int i = 1; i < FIRE_METAL_MAX_BUFS; ++i) release_buf_slot(&st->bufs[i]);
        st->ev_listener = nil; st->done_event = nil; st->ane_queue = nil;
        free(st);
    }}
}

static int ane_wait_gpu_cb(void *ctx_ptr, uint64_t job_h, int ordered) {
    if (@available(macOS 26.0, *)) {
        FireMetalCtx *c = (FireMetalCtx *)ctx_ptr;
        FireAneState *st = c ? (FireAneState *)c->ane_state : NULL;
        if (!st || !job_h || job_h > st->job_seq) { fire_metal_set_err("aneWait invalid job handle"); return 0; }
        if (c->lost) { fire_metal_set_err("The GPU stopped responding, this Metal context is lost"); return 0; }
        FireAneJob *job = &st->jobs[(job_h - 1) % FIRE_ANE_MAX_JOBS];
        if (job->seq == job_h && atomic_load_explicit(&job->done_seq, memory_order_acquire) == job_h && !job->ok) {
            fire_metal_set_err(job->err[0] ? job->err : "ANE prediction failed"); return 0;
        }
        if (c->active_slot >= 0 && !fire_metal_commit(c)) return 0;
        if (ordered) c->ordered = 1;
        if (st->done_event.signaledValue < job_h) [c->queue waitForEvent:st->done_event value:job_h];
        return 1;
    }
    return 0;
}

static FireAneState *ane_ensure_state(FireMetalCtx *c) API_AVAILABLE(macos(26.0)) {
    if (c->ane_state) return (FireAneState *)c->ane_state;
    FireAneState *st = (FireAneState *)calloc(1, sizeof(FireAneState));
    if (!st) { fire_metal_set_err("OOM FireAneState"); return NULL; }
    dispatch_queue_attr_t qa = dispatch_queue_attr_make_with_qos_class(DISPATCH_QUEUE_SERIAL, QOS_CLASS_USER_INTERACTIVE, 0);
    st->ane_queue = dispatch_queue_create("fire.metal.ane", qa);
    st->ev_listener = [[MTLSharedEventListener alloc] initWithDispatchQueue:st->ane_queue];
    st->done_event = [c->device newSharedEvent];
    if (!st->ane_queue || !st->ev_listener || !st->done_event) {
        ane_cleanup_cb(st, 0); fire_metal_set_err("Failed initializing ANE event/queue state"); return NULL;
    }
    c->ane_state = st; c->ane_cleanup = ane_cleanup_cb; c->ane_wait_gpu = ane_wait_gpu_cb;
    return st;
}

static pthread_mutex_t g_ane_plan_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_ane_plan_cv = PTHREAD_COND_INITIALIZER;
static int g_ane_plan_inflight = 0;

enum { FIRE_ANE_VERIFIED_DIGEST_CAP = 64 };
static uint8_t g_verified_mil_digests[FIRE_ANE_VERIFIED_DIGEST_CAP][CC_SHA256_DIGEST_LENGTH];
static size_t g_verified_mil_cnt = 0;
static size_t g_verified_mil_next = 0;
static _Atomic uint64_t g_plan_clone_seq = 0;

static void sha256_update_u64_le(CC_SHA256_CTX *ctx, uint64_t v) {
    uint8_t le[8];
    for (int i = 0; i < 8; ++i) le[i] = (uint8_t)((v >> (i * 8)) & 0xFFu);
    CC_SHA256_Update(ctx, le, 8);
}

static NSString *resolve_mlmodelc_dir(NSURL *url) {
    if (!url) return nil;
    NSString *dir = [url URLByResolvingSymlinksInPath].path;
    if (!dir || dir.length == 0) dir = url.path;
    if (!dir || dir.length == 0) return nil;
    return dir;
}

static int capture_artifact_stamp_dir(NSString *dir, FireAneArtifactStamp *out) {
    if (out) memset(out, 0, sizeof(*out));
    if (!dir || dir.length == 0 || !dir.UTF8String || !out) return 0;

    struct stat dst;
    if (stat(dir.UTF8String, &dst) != 0 || !S_ISDIR(dst.st_mode)) {
        return 0;
    }

    NSString *coremlPath = [dir stringByAppendingPathComponent:@"coremldata.bin"];
    NSString *milPath = [dir stringByAppendingPathComponent:@"model.mil"];
    if (!coremlPath.UTF8String || !milPath.UTF8String) return 0;

    struct stat cst, mst;
    if (stat(coremlPath.UTF8String, &cst) != 0 || !S_ISREG(cst.st_mode) || cst.st_size <= 0) {
        return 0;
    }
    if (stat(milPath.UTF8String, &mst) != 0 || !S_ISREG(mst.st_mode) || mst.st_size <= 0) {
        return 0;
    }

    out->dir = (FireAneFileStamp){ dst.st_dev, dst.st_ino, dst.st_mtimespec, dst.st_size };
    out->cd = (FireAneFileStamp){ cst.st_dev, cst.st_ino, cst.st_mtimespec, cst.st_size };
    out->mil = (FireAneFileStamp){ mst.st_dev, mst.st_ino, mst.st_mtimespec, mst.st_size };

    NSString *weightPath = [dir stringByAppendingPathComponent:@"weights/weight.bin"];
    if (!weightPath.UTF8String) {
        memset(out, 0, sizeof(*out));
        return 0;
    }
    struct stat wst;
    if (stat(weightPath.UTF8String, &wst) == 0) {
        if (!S_ISREG(wst.st_mode)) {
            memset(out, 0, sizeof(*out));
            return 0;
        }
        out->has_weights = 1;
        out->weights = (FireAneFileStamp){ wst.st_dev, wst.st_ino, wst.st_mtimespec, wst.st_size };
    } else if (errno == ENOENT || errno == ENOTDIR) {
        out->has_weights = 0;
    } else {
        memset(out, 0, sizeof(*out));
        return 0;
    }
    // The metadata-only path must reject a missing FANE blob too. An
    // inline model or a model with a different weights name is still valid.
    if (!out->has_weights || out->weights.size == 0) {
        static const char ref[] = "\"@model_path/weights/weight.bin\"";
        NSData *mil = [NSData dataWithContentsOfFile:milPath options:NSDataReadingMappedIfSafe error:nil];
        if (!mil || (off_t)mil.length != mst.st_size ||
            memmem(mil.bytes, mil.length, ref, sizeof(ref) - 1) != NULL) {
            memset(out, 0, sizeof(*out));
            return 0;
        }
    }
    out->has_digest = 0;
    out->valid = 1;
    return 1;
}

static int file_stamps_equal(const FireAneFileStamp *a, const FireAneFileStamp *b) {
    return a->dev == b->dev &&
           a->ino == b->ino &&
           a->mtime.tv_sec == b->mtime.tv_sec &&
           a->mtime.tv_nsec == b->mtime.tv_nsec &&
           a->size == b->size;
}

static int artifact_stamps_equal(const FireAneArtifactStamp *a, const FireAneArtifactStamp *b) {
    if (!a || !b || !a->valid || !b->valid) return 0;
    if (a->has_weights != b->has_weights) return 0;
    if (a->has_digest != b->has_digest) return 0;
    if (!file_stamps_equal(&a->dir, &b->dir)) return 0;
    if (!file_stamps_equal(&a->cd, &b->cd)) return 0;
    if (!file_stamps_equal(&a->mil, &b->mil)) return 0;
    if (a->has_weights && !file_stamps_equal(&a->weights, &b->weights)) return 0;
    if (a->has_digest && memcmp(a->digest, b->digest, CC_SHA256_DIGEST_LENGTH) != 0) return 0;
    return 1;
}

static int compute_mlmodelc_mil_digest_dir(NSString *dir,
                                           uint8_t out_digest[CC_SHA256_DIGEST_LENGTH],
                                           FireAneArtifactStamp *out_stamp) {
    if (out_stamp) memset(out_stamp, 0, sizeof(*out_stamp));
    if (!dir || dir.length == 0 || !out_digest) return 0;

    const NSUInteger kMaxFileBytes = 16u * 1024u * 1024u;
    FireAneArtifactStamp stamp_before;
    if (!capture_artifact_stamp_dir(dir, &stamp_before) || !stamp_before.valid) return 0;
    if (stamp_before.cd.size <= 0 || stamp_before.cd.size > (off_t)kMaxFileBytes) return 0;
    if (stamp_before.mil.size <= 0 || stamp_before.mil.size > (off_t)kMaxFileBytes) return 0;

    NSString *coremlPath = [dir stringByAppendingPathComponent:@"coremldata.bin"];
    NSString *milPath = [dir stringByAppendingPathComponent:@"model.mil"];
    NSData *coreml = [NSData dataWithContentsOfFile:coremlPath options:0 error:nil];
    NSData *mil = [NSData dataWithContentsOfFile:milPath options:0 error:nil];
    if (!coreml || (off_t)coreml.length != stamp_before.cd.size) return 0;
    if (!mil || (off_t)mil.length != stamp_before.mil.size) return 0;

    if (!stamp_before.has_weights &&
        memmem(mil.bytes, mil.length, "@model_path/weights/", 20) != NULL) {
        return 0;
    }

    FireAneArtifactStamp stamp_after;
    if (!capture_artifact_stamp_dir(dir, &stamp_after) ||
        !artifact_stamps_equal(&stamp_before, &stamp_after)) {
        return 0;
    }

    uint8_t has_weights = stamp_after.has_weights ? 1 : 0;
    uint64_t weight_bytes = has_weights ? (uint64_t)stamp_after.weights.size : 0;

    static const char kDomain[] = "FANE_MIL_PLAN_V1";
    CC_SHA256_CTX sha;
    CC_SHA256_Init(&sha);
    CC_SHA256_Update(&sha, kDomain, (CC_LONG)sizeof(kDomain));
    sha256_update_u64_le(&sha, (uint64_t)coreml.length);
    CC_SHA256_Update(&sha, coreml.bytes, (CC_LONG)coreml.length);
    sha256_update_u64_le(&sha, (uint64_t)mil.length);
    CC_SHA256_Update(&sha, mil.bytes, (CC_LONG)mil.length);
    CC_SHA256_Update(&sha, &has_weights, 1);
    sha256_update_u64_le(&sha, weight_bytes);
    CC_SHA256_Final(out_digest, &sha);

    if (out_stamp) {
        stamp_after.has_digest = 1;
        memcpy(stamp_after.digest, out_digest, CC_SHA256_DIGEST_LENGTH);
        *out_stamp = stamp_after;
    }
    return 1;
}

static int lookup_verified_mil_digest(const uint8_t digest[CC_SHA256_DIGEST_LENGTH]) {
    pthread_mutex_lock(&g_ane_plan_mu);
    int found = 0;
    for (size_t i = 0; i < g_verified_mil_cnt; ++i) {
        if (memcmp(g_verified_mil_digests[i], digest, CC_SHA256_DIGEST_LENGTH) == 0) {
            found = 1;
            break;
        }
    }
    pthread_mutex_unlock(&g_ane_plan_mu);
    return found;
}

static void record_verified_mil_digest(const uint8_t digest[CC_SHA256_DIGEST_LENGTH]) {
    pthread_mutex_lock(&g_ane_plan_mu);
    for (size_t i = 0; i < g_verified_mil_cnt; ++i) {
        if (memcmp(g_verified_mil_digests[i], digest, CC_SHA256_DIGEST_LENGTH) == 0) {
            pthread_mutex_unlock(&g_ane_plan_mu);
            return;
        }
    }
    memcpy(g_verified_mil_digests[g_verified_mil_next], digest, CC_SHA256_DIGEST_LENGTH);
    g_verified_mil_next = (g_verified_mil_next + 1) % FIRE_ANE_VERIFIED_DIGEST_CAP;
    if (g_verified_mil_cnt < FIRE_ANE_VERIFIED_DIGEST_CAP) g_verified_mil_cnt++;
    pthread_mutex_unlock(&g_ane_plan_mu);
}

static int verify_src_dir_matches_stamp(NSString *srcDir, const FireAneArtifactStamp *expected_stamp) {
    if (!expected_stamp || !expected_stamp->valid) return 0;
    FireAneArtifactStamp chk_stamp;
    memset(&chk_stamp, 0, sizeof(chk_stamp));
    int ok = 0;
    if (expected_stamp->has_digest) {
        uint8_t chk_d[CC_SHA256_DIGEST_LENGTH];
        ok = compute_mlmodelc_mil_digest_dir(srcDir, chk_d, &chk_stamp);
    } else {
        ok = capture_artifact_stamp_dir(srcDir, &chk_stamp);
    }
    return ok && artifact_stamps_equal(expected_stamp, &chk_stamp);
}

static NSURL *create_fresh_plan_clone_url_dir(NSString *srcDir,
                                              const FireAneArtifactStamp *expected_stamp,
                                              uint64_t nonce,
                                              NSString **out_parent_dir) {
    if (out_parent_dir) *out_parent_dir = nil;
    if (!srcDir || srcDir.length == 0) return nil;
    if (!expected_stamp || !expected_stamp->valid) return nil;
    if (!verify_src_dir_matches_stamp(srcDir, expected_stamp)) {
        return nil;
    }

    NSFileManager *fm = [NSFileManager defaultManager];
    NSArray<NSString *> *entries = [fm contentsOfDirectoryAtPath:srcDir error:nil];
    if (!entries || entries.count == 0) return nil;

    NSString *tmplStr = [NSTemporaryDirectory() stringByAppendingPathComponent:@".fane_plan_XXXXXX"];
    const char *tmplFs = tmplStr.fileSystemRepresentation;
    if (!tmplFs) return nil;
    size_t tmplLen = strlen(tmplFs);
    char *tmplBuf = (char *)malloc(tmplLen + 1);
    if (!tmplBuf) return nil;
    memcpy(tmplBuf, tmplFs, tmplLen + 1);
    char *created = mkdtemp(tmplBuf);
    if (!created) {
        free(tmplBuf);
        return nil;
    }
    NSString *parentDir = [fm stringWithFileSystemRepresentation:created length:strlen(created)];
    free(tmplBuf);
    if (!parentDir) return nil;

    NSString *tmpDir = [parentDir stringByAppendingPathComponent:@"model.mlmodelc"];
    NSError *err = nil;
    if (![fm createDirectoryAtPath:tmpDir withIntermediateDirectories:NO attributes:nil error:&err]) {
        [fm removeItemAtPath:parentDir error:nil];
        return nil;
    }

    int saw_mil = 0;
    for (NSString *entry in entries) {
        NSString *src = [srcDir stringByAppendingPathComponent:entry];
        NSString *dst = [tmpDir stringByAppendingPathComponent:entry];
        if ([entry isEqualToString:@"model.mil"]) {
            NSData *milData = [NSData dataWithContentsOfFile:src options:0 error:nil];
            if (!milData || milData.length == 0) {
                [fm removeItemAtPath:parentDir error:nil];
                return nil;
            }
            NSMutableData *mod = [NSMutableData dataWithCapacity:milData.length + 65];
            [mod appendData:milData];
            uint8_t pad[65];
            for (int b = 0; b < 64; ++b) {
                pad[b] = ((nonce >> b) & 1ULL) ? (uint8_t)'\t' : (uint8_t)' ';
            }
            pad[64] = (uint8_t)'\n';
            [mod appendBytes:pad length:sizeof(pad)];
            NSError *werr = nil;
            if (![mod writeToFile:dst options:0 error:&werr]) {
                [fm removeItemAtPath:parentDir error:nil];
                return nil;
            }
            saw_mil = 1;
        } else if ([entry isEqualToString:@"weights"]) {
            NSError *lerr = nil;
            if (![fm createSymbolicLinkAtPath:dst withDestinationPath:src error:&lerr]) {
                NSError *cerr = nil;
                if (![fm copyItemAtPath:src toPath:dst error:&cerr]) {
                    [fm removeItemAtPath:parentDir error:nil];
                    return nil;
                }
            }
        } else {
            NSError *cerr = nil;
            if (![fm copyItemAtPath:src toPath:dst error:&cerr]) {
                [fm removeItemAtPath:parentDir error:nil];
                return nil;
            }
        }
    }

    if (!saw_mil) {
        [fm removeItemAtPath:parentDir error:nil];
        return nil;
    }
    if (!verify_src_dir_matches_stamp(srcDir, expected_stamp)) {
        [fm removeItemAtPath:parentDir error:nil];
        return nil;
    }
    if (out_parent_dir) *out_parent_dir = parentDir;
    return [NSURL fileURLWithPath:tmpDir isDirectory:YES];
}

API_AVAILABLE(macos(14.4))
@interface FireAnePlanBox : NSObject
@property (nonatomic, assign) int done;
@property (nonatomic, assign) int timedOut;
@property (nonatomic, copy, nullable) NSString *cleanupDir;
@property (nonatomic, copy, nullable) NSString *extraCleanupDir;
@property (nonatomic, strong, nullable) MLComputePlan *plan;
@property (nonatomic, strong, nullable) NSError *planErr;
@end

@implementation FireAnePlanBox
@end

typedef struct {
    int conv_total;
    int conv_ane;
    int non_ane;
    int nil_usage;
    char first_offender[256];
    char first_nil_op[128];
} FireAnePlanStats;

static int is_constexpr_op_name(NSString *name) {
    if (!name) return 0;
    return [name isEqualToString:@"const"] ||
           [name hasSuffix:@".const"] ||
           [name containsString:@"constexpr"];
}

static int is_conv_op_name(NSString *name) {
    if (!name) return 0;
    return [name isEqualToString:@"conv"] ||
           [name hasSuffix:@".conv"];
}

static NSString *ane_device_name(id<MLComputeDeviceProtocol> dev) API_AVAILABLE(macos(14.4)) {
    if (!dev) return @"none";
    if ([dev isKindOfClass:[MLNeuralEngineComputeDevice class]]) return @"ANE";
    if ([dev isKindOfClass:[MLGPUComputeDevice class]]) return @"GPU";
    if ([dev isKindOfClass:[MLCPUComputeDevice class]]) return @"CPU";
    return NSStringFromClass([dev class]) ?: @"unknown";
}

static void walk_program_block(MLComputePlan *plan, MLModelStructureProgramBlock *block,
                               FireAnePlanStats *stats) API_AVAILABLE(macos(14.4)) {
    if (!block) return;
    for (MLModelStructureProgramOperation *op in block.operations) {
        NSString *name = op.operatorName ?: @"<unknown>";
        if (!is_constexpr_op_name(name)) {
            int is_conv = is_conv_op_name(name);
            if (is_conv) stats->conv_total++;
            MLComputePlanDeviceUsage *usage = [plan computeDeviceUsageForMLProgramOperation:op];
            if (!usage) {
                stats->nil_usage++;
                if (!stats->first_nil_op[0]) {
                    snprintf(stats->first_nil_op, sizeof(stats->first_nil_op),
                             "%s", name.UTF8String ?: "<unknown>");
                }
            } else {
                id<MLComputeDeviceProtocol> pref = usage.preferredComputeDevice;
                if (pref && [pref isKindOfClass:[MLNeuralEngineComputeDevice class]]) {
                    if (is_conv) stats->conv_ane++;
                } else {
                    stats->non_ane++;
                    if (!stats->first_offender[0]) {
                        NSMutableArray<NSString *> *sups = [NSMutableArray array];
                        for (id<MLComputeDeviceProtocol> sd in usage.supportedComputeDevices) {
                            [sups addObject:ane_device_name(sd)];
                        }
                        NSString *supStr = sups.count ? [sups componentsJoinedByString:@"+"] : @"none";
                        snprintf(stats->first_offender, sizeof(stats->first_offender),
                                 "%s on %s (supported: %s)",
                                 name.UTF8String ?: "<unknown>",
                                 ane_device_name(pref).UTF8String ?: "none",
                                 supStr.UTF8String ?: "none");
                    }
                }
            }
        }
        for (MLModelStructureProgramBlock *sub in op.blocks) {
            walk_program_block(plan, sub, stats);
        }
    }
}

static int64_t timespec_rem_ns(const struct timespec *deadline) {
    struct timespec now;
    clock_gettime(CLOCK_REALTIME, &now);
    int64_t ds = (int64_t)deadline->tv_sec - (int64_t)now.tv_sec;
    int64_t dn = (int64_t)deadline->tv_nsec - (int64_t)now.tv_nsec;
    if (ds < 0 || (ds == 0 && dn <= 0)) return 0;
    if (ds > 3600) ds = 3600;
    return ds * 1000000000LL + dn;
}

static int ane_load_compute_plan_once(NSURL *url, const struct timespec *deadline,
                                      NSString * _Nullable cleanup_dir,
                                      int * _Nullable out_cleanup_deferred,
                                      NSString * _Nullable extra_cleanup_dir,
                                      int * _Nullable out_extra_deferred,
                                      MLComputePlan * _Nullable *out_plan,
                                      char *err_buf, size_t err_cap,
                                      int *out_stalled) API_AVAILABLE(macos(14.4)) {
    if (out_plan) *out_plan = nil;
    if (out_stalled) *out_stalled = 0;
    if (out_cleanup_deferred) *out_cleanup_deferred = 0;
    if (out_extra_deferred) *out_extra_deferred = 0;

    pthread_mutex_lock(&g_ane_plan_mu);
    while (g_ane_plan_inflight) {
        int rc = pthread_cond_timedwait(&g_ane_plan_cv, &g_ane_plan_mu, deadline);
        if (rc == ETIMEDOUT) break;
    }
    if (g_ane_plan_inflight) {
        pthread_mutex_unlock(&g_ane_plan_mu);
        if (out_stalled) *out_stalled = 1;
        if (err_buf && err_cap > 0)
            snprintf(err_buf, err_cap, "ANE verify failed: previous MLComputePlan load still in flight");
        return 0;
    }
    if (timespec_rem_ns(deadline) <= 0) {
        pthread_mutex_unlock(&g_ane_plan_mu);
        if (out_stalled) *out_stalled = 0;
        if (err_buf && err_cap > 0)
            snprintf(err_buf, err_cap, "ANE verify failed: MLComputePlan deadline expired before start");
        return 0;
    }
    g_ane_plan_inflight = 1;
    pthread_mutex_unlock(&g_ane_plan_mu);

    FireAnePlanBox *box = [[FireAnePlanBox alloc] init];
    box.cleanupDir = cleanup_dir;
    box.extraCleanupDir = extra_cleanup_dir;
    MLModelConfiguration *cfg = [[MLModelConfiguration alloc] init];
    cfg.computeUnits = MLComputeUnitsCPUAndNeuralEngine;

    [MLComputePlan loadContentsOfURL:url
                       configuration:cfg
                   completionHandler:^(MLComputePlan * _Nullable cp, NSError * _Nullable err) {
        pthread_mutex_lock(&g_ane_plan_mu);
        box.plan = cp;
        box.planErr = err;
        box.done = 1;
        int was_timed_out = box.timedOut;
        NSString *cd = was_timed_out ? box.cleanupDir : nil;
        NSString *ecd = was_timed_out ? box.extraCleanupDir : nil;
        box.cleanupDir = nil;
        box.extraCleanupDir = nil;
        g_ane_plan_inflight = 0;
        pthread_cond_broadcast(&g_ane_plan_cv);
        pthread_mutex_unlock(&g_ane_plan_mu);
        if (cd || ecd) {
            @autoreleasepool {
                NSFileManager *fm = [NSFileManager defaultManager];
                if (cd) [fm removeItemAtPath:cd error:nil];
                if (ecd) [fm removeItemAtPath:ecd error:nil];
            }
        }
    }];

    pthread_mutex_lock(&g_ane_plan_mu);
    while (!box.done) {
        int rc = pthread_cond_timedwait(&g_ane_plan_cv, &g_ane_plan_mu, deadline);
        if (rc == ETIMEDOUT) break;
    }
    int finished = box.done;
    if (!finished) {
        box.timedOut = 1;
        if (out_cleanup_deferred) *out_cleanup_deferred = (cleanup_dir != nil) ? 1 : 0;
        if (out_extra_deferred) *out_extra_deferred = (extra_cleanup_dir != nil) ? 1 : 0;
    } else {
        box.cleanupDir = nil;
        box.extraCleanupDir = nil;
    }
    MLComputePlan *plan = finished ? box.plan : nil;
    NSError *planErr = finished ? box.planErr : nil;
    pthread_mutex_unlock(&g_ane_plan_mu);

    if (!finished) {
        if (out_stalled) *out_stalled = 1;
        if (err_buf && err_cap > 0)
            snprintf(err_buf, err_cap, "ANE verify failed: MLComputePlan load timed out (>30s)");
        return 0;
    }
    if (!plan) {
        if (err_buf && err_cap > 0)
            snprintf(err_buf, err_cap, "ANE verify failed: MLComputePlan load error: %s",
                     planErr.localizedDescription.UTF8String ?: "unknown");
        return 0;
    }
    if (out_plan) *out_plan = plan;
    return 1;
}

// Thread-safe public CoreML MLComputePlan ANE residency verifier.
// Uses an in-process content-addressed MIL digest cache (passing plans only),
// serializes MLComputePlan loading behind g_ane_plan_mu + g_ane_plan_cv with
// a single bounded 30s CLOCK_REALTIME deadline and ARC-owned FireAnePlanBox,
// revalidates artifact metadata + digest stamps against TOCTOU mutation on a
// single resolved directory path, and falls back to a zero-copy perturbed temp
// .mlmodelc clone when macOS 27.0 E5BundleCache returns zombie nil device usage.
static int verify_ane_compute_plan_dir(NSString *dir,
                                       NSString * _Nullable extra_cleanup_dir,
                                       int * _Nullable out_extra_deferred,
                                       char *err_buf, size_t err_cap,
                                       int *out_stalled,
                                       FireAneArtifactStamp *out_stamp) {
    if (out_stalled) *out_stalled = 0;
    if (out_stamp) memset(out_stamp, 0, sizeof(*out_stamp));
    if (out_extra_deferred) *out_extra_deferred = 0;
    if (!dir || dir.length == 0) {
        if (err_buf && err_cap > 0) snprintf(err_buf, err_cap, "ANE verify failed: invalid model dir");
        return 0;
    }
    if (@available(macOS 14.4, *)) {
        @autoreleasepool {
            NSURL *resolved_url = [NSURL fileURLWithPath:dir isDirectory:YES];

            FireAneArtifactStamp pre_stamp;
            memset(&pre_stamp, 0, sizeof(pre_stamp));
            uint8_t digest[CC_SHA256_DIGEST_LENGTH];
            int has_digest = compute_mlmodelc_mil_digest_dir(dir, digest, &pre_stamp);
            if (has_digest && pre_stamp.valid && lookup_verified_mil_digest(digest)) {
                if (out_stamp) *out_stamp = pre_stamp;
                return 1;
            }
            if (!pre_stamp.valid) {
                capture_artifact_stamp_dir(dir, &pre_stamp);
            }
            if (!pre_stamp.valid) {
                if (err_buf && err_cap > 0)
                    snprintf(err_buf, err_cap, "ANE verify failed: missing, empty or unreadable model artifact");
                return 0;
            }

            struct timespec deadline;
            clock_gettime(CLOCK_REALTIME, &deadline);
            deadline.tv_sec += 30;

            for (int attempt = 0; attempt < 3; ++attempt) {
                NSURL *target_url = resolved_url;
                NSURL *clone_url = nil;
                NSString *clone_parent_dir = nil;
                if (attempt >= 1) {
                    uint64_t seq = atomic_fetch_add_explicit(&g_plan_clone_seq, 1, memory_order_relaxed);
                    uint64_t nonce = clock_gettime_nsec_np(CLOCK_MONOTONIC) ^ ((uint64_t)getpid() << 32) ^ seq;
                    clone_url = create_fresh_plan_clone_url_dir(dir, &pre_stamp, nonce, &clone_parent_dir);
                    if (!clone_url) {
                        if (err_buf && err_cap > 0) {
                            snprintf(err_buf, err_cap,
                                     "ANE verify failed: could not create fresh .mlmodelc clone after nil device usage");
                        }
                        return 0;
                    }
                    target_url = clone_url;
                }

                MLComputePlan *plan = nil;
                int cleanup_deferred = 0;
                int extra_deferred = 0;
                int ok = ane_load_compute_plan_once(target_url, &deadline,
                                                    clone_parent_dir, &cleanup_deferred,
                                                    extra_cleanup_dir, &extra_deferred,
                                                    &plan, err_buf, err_cap, out_stalled);
                if (cleanup_deferred) clone_parent_dir = nil;
                if (extra_deferred && out_extra_deferred) *out_extra_deferred = 1;
                if (!ok) {
                    if (clone_parent_dir) {
                        [[NSFileManager defaultManager] removeItemAtPath:clone_parent_dir error:nil];
                        clone_parent_dir = nil;
                    }
                    return 0;
                }

                MLModelStructureProgram *prog = plan.modelStructure.program;
                int has_prog = (prog != nil);
                FireAnePlanStats stats;
                memset(&stats, 0, sizeof(stats));
                if (has_prog) {
                    NSArray<NSString *> *fnNames = [prog.functions.allKeys sortedArrayUsingSelector:@selector(compare:)];
                    for (NSString *fnName in fnNames) {
                        MLModelStructureProgramFunction *fn = prog.functions[fnName];
                        walk_program_block(plan, fn.block, &stats);
                    }
                }
                prog = nil;
                plan = nil;
                if (clone_parent_dir) {
                    [[NSFileManager defaultManager] removeItemAtPath:clone_parent_dir error:nil];
                    clone_parent_dir = nil;
                }
                clone_url = nil;

                if (!has_prog) {
                    if (err_buf && err_cap > 0)
                        snprintf(err_buf, err_cap, "ANE verify failed: model has no MLProgram structure");
                    return 0;
                }
                // Never retry genuine non-ANE (CPU/GPU) placements.
                if (stats.non_ane > 0) {
                    if (err_buf && err_cap > 0) {
                        snprintf(err_buf, err_cap,
                                 "ANE verify failed: %d non-ANE op(s) (first: %s; conv=%d/%d on ANE)",
                                 stats.non_ane, stats.first_offender, stats.conv_ane, stats.conv_total);
                    }
                    return 0;
                }
                // Retry macOS 27.0 E5BundleCache zombie nil device-usage reports via a fresh clone within deadline.
                if (stats.nil_usage > 0) {
                    if (attempt < 2 && timespec_rem_ns(&deadline) > 0) {
                        continue;
                    }
                    if (err_buf && err_cap > 0) {
                        snprintf(err_buf, err_cap,
                                 "ANE verify failed: %d op(s) missing device usage (nil) (first: %s; conv=%d/%d on ANE)",
                                 stats.nil_usage, stats.first_nil_op[0] ? stats.first_nil_op : "<unknown>",
                                 stats.conv_ane, stats.conv_total);
                    }
                    return 0;
                }
                if (stats.conv_total <= 0 || stats.conv_ane != stats.conv_total) {
                    if (err_buf && err_cap > 0) {
                        snprintf(err_buf, err_cap,
                                 "ANE verify failed: expected conv ops on ANE (conv=%d/%d)",
                                 stats.conv_ane, stats.conv_total);
                    }
                    return 0;
                }
                FireAneArtifactStamp post_stamp;
                memset(&post_stamp, 0, sizeof(post_stamp));
                uint8_t post_digest[CC_SHA256_DIGEST_LENGTH];
                int post_ok = has_digest
                    ? compute_mlmodelc_mil_digest_dir(dir, post_digest, &post_stamp)
                    : capture_artifact_stamp_dir(dir, &post_stamp);
                if (!pre_stamp.valid || !post_ok || !post_stamp.valid ||
                    !artifact_stamps_equal(&pre_stamp, &post_stamp)) {
                    if (err_buf && err_cap > 0) {
                        snprintf(err_buf, err_cap, "ANE verify failed: model artifact mutated during verification");
                    }
                    return 0;
                }
                if (has_digest) record_verified_mil_digest(post_digest);
                if (out_stamp) *out_stamp = post_stamp;
                return 1;
            }
            return 0;
        }
    } else {
        if (err_buf && err_cap > 0)
            snprintf(err_buf, err_cap, "ANE verify failed: MLComputePlan requires macOS 14.4+");
        return 0;
    }
}

// Thread-safe CoreML model load helper: NEVER calls fire_sys_store_*,
// NEVER calls fire_metal_set_err* (_Thread_local), NEVER touches st->* or c->*.
static int build_ane_model_from_url(NSURL *url, NSString *temp_path, FireAneModel *out,
                                    char *err_buf, size_t err_cap) API_AVAILABLE(macos(26.0)) {
    MLModelConfiguration *cfg = [[MLModelConfiguration alloc] init];
    cfg.computeUnits = MLComputeUnitsCPUAndNeuralEngine;
    NSError *err = nil;
    MLModel *model = [MLModel modelWithContentsOfURL:url configuration:cfg error:&err];
    if (!model) {
        if (err_buf && err_cap > 0)
            snprintf(err_buf, err_cap, "CoreML load failed: %s", err.localizedDescription.UTF8String ?: "unknown");
        return 0;
    }
    NSDictionary<NSString *, MLFeatureDescription *> *inD = model.modelDescription.inputDescriptionsByName;
    NSDictionary<NSString *, MLFeatureDescription *> *outD = model.modelDescription.outputDescriptionsByName;
    NSArray<NSString *> *inN = [inD.allKeys sortedArrayUsingSelector:@selector(compare:)];
    NSArray<NSString *> *outN = [outD.allKeys sortedArrayUsingSelector:@selector(compare:)];
    NSMutableArray<NSArray<NSNumber *> *> *inS = [NSMutableArray arrayWithCapacity:inN.count];
    NSMutableArray<NSArray<NSNumber *> *> *outS = [NSMutableArray arrayWithCapacity:outN.count];
    for (NSString *k in inN) [inS addObject:(inD[k].multiArrayConstraint.shape ?: @[])];
    for (NSString *k in outN) [outS addObject:(outD[k].multiArrayConstraint.shape ?: @[])];
    *out = (FireAneModel){0};
    out->model = model; out->in_names = inN; out->out_names = outN;
    out->in_shapes = inS; out->out_shapes = outS; out->temp_path = temp_path;
    return 1;
}

static uint64_t register_loaded_model(FireAneState *st, FireAneModel *m) API_AVAILABLE(macos(26.0)) {
    int slot = 0;
    for (int i = 1; i < FIRE_ANE_MAX_MODELS; ++i) if (!st->models[i].model) { slot = i; break; }
    if (!slot) {
        release_model_slot(m);
        fire_metal_set_err("ANE model table full");
        return 0;
    }
    st->models[slot] = *m;
    *m = (FireAneModel){0};
    return (uint64_t)slot;
}

static uint64_t register_mlmodel(FireAneState *st, NSURL *url, NSString *temp_path,
                                 int verify_ane) API_AVAILABLE(macos(26.0)) {
    int slot = 0;
    for (int i = 1; i < FIRE_ANE_MAX_MODELS; ++i) if (!st->models[i].model) { slot = i; break; }
    if (!slot) {
        if (temp_path) [[NSFileManager defaultManager] removeItemAtPath:temp_path error:nil];
        fire_metal_set_err("ANE model table full"); return 0;
    }
    NSString *dir = resolve_mlmodelc_dir(url);
    if (!dir || dir.length == 0) {
        if (temp_path) [[NSFileManager defaultManager] removeItemAtPath:temp_path error:nil];
        fire_metal_set_err("CoreML load failed: invalid model URL");
        return 0;
    }
    NSURL *resolved_url = [NSURL fileURLWithPath:dir isDirectory:YES];
    char err_buf[512] = {0};
    FireAneArtifactStamp verified_stamp;
    memset(&verified_stamp, 0, sizeof(verified_stamp));
    int temp_deferred = 0;
    if (verify_ane && !verify_ane_compute_plan_dir(dir, temp_path, &temp_deferred,
                                                   err_buf, sizeof(err_buf),
                                                   NULL, &verified_stamp)) {
        if (temp_path && !temp_deferred) {
            [[NSFileManager defaultManager] removeItemAtPath:temp_path error:nil];
        }
        fire_metal_set_err(err_buf[0] ? err_buf : "ANE compute plan verification failed");
        return 0;
    }
    FireAneModel m = {0};
    if (!build_ane_model_from_url(resolved_url, temp_path, &m, err_buf, sizeof(err_buf))) {
        if (temp_path) [[NSFileManager defaultManager] removeItemAtPath:temp_path error:nil];
        fire_metal_set_err(err_buf[0] ? err_buf : "CoreML load failed");
        return 0;
    }
    if (verify_ane) {
        FireAneArtifactStamp loaded_stamp;
        memset(&loaded_stamp, 0, sizeof(loaded_stamp));
        int ok = 0;
        if (verified_stamp.has_digest) {
            uint8_t loaded_digest[CC_SHA256_DIGEST_LENGTH];
            ok = compute_mlmodelc_mil_digest_dir(dir, loaded_digest, &loaded_stamp);
        } else {
            ok = capture_artifact_stamp_dir(dir, &loaded_stamp);
        }
        if (!ok || !artifact_stamps_equal(&verified_stamp, &loaded_stamp)) {
            release_model_slot(&m);
            fire_metal_set_err("ANE verify failed: model artifact mutated before load");
            return 0;
        }
    }
    st->models[slot] = m;
    return (uint64_t)slot;
}

static uint64_t claim_preloaded_model(FireAneState *st, uint64_t key, NSString *cPath,
                                      int verify_ane, int *out_verify_failed) API_AVAILABLE(macos(26.0)) {
    if (out_verify_failed) *out_verify_failed = 0;
    if (!cPath || st->preload_cnt <= 0) return 0;
    int cnt = st->preload_cnt;
    if (cnt > FIRE_ANE_MAX_MODELS) cnt = FIRE_ANE_MAX_MODELS;
    for (int i = 0; i < cnt; ++i) {
        if (st->preloads[i].key != key || !st->preloads[i].path ||
            ![st->preloads[i].path isEqualToString:cPath]) {
            continue;
        }
        if (st->preloads[i].verify_failed) {
            char err_copy[512];
            memcpy(err_copy, st->preloads[i].err, sizeof(err_copy));
            err_copy[sizeof(err_copy) - 1] = '\0';
            st->preloads[i].path = nil;
            st->preloads[i].key = 0;
            st->preloads[i].verified = 0;
            st->preloads[i].verify_failed = 0;
            st->preloads[i].err[0] = '\0';
            if (verify_ane) {
                fire_metal_set_err(err_copy[0] ? err_copy : "ANE compute plan verification failed");
                if (out_verify_failed) *out_verify_failed = 1;
            }
            return 0;
        }
        if (!st->preloads[i].model.model) continue;
        if (verify_ane && !st->preloads[i].verified) {
            // Discard unverified preload so caller verifies and loads the exact same
            // current on-disk .mlmodelc via register_mlmodel(..., verify_ane=1).
            release_model_slot(&st->preloads[i].model);
            st->preloads[i].path = nil;
            st->preloads[i].key = 0;
            st->preloads[i].verified = 0;
            st->preloads[i].verify_failed = 0;
            st->preloads[i].err[0] = '\0';
            return 0;
        }
        FireAneModel m = st->preloads[i].model;
        st->preloads[i].model = (FireAneModel){0};
        st->preloads[i].path = nil;
        st->preloads[i].key = 0;
        st->preloads[i].verified = 0;
        st->preloads[i].verify_failed = 0;
        st->preloads[i].err[0] = '\0';
        return register_loaded_model(st, &m);
    }
    return 0;
}

static void load_preload_slot(FireAnePreloadSlot *slot, int verify_ane) API_AVAILABLE(macos(26.0)) {
    NSString *dir = slot->resolved_dir;
    NSURL *resolved_url = slot->url;
    if (!dir || dir.length == 0 || !resolved_url) {
        snprintf(slot->err, sizeof(slot->err), "CoreML load failed: invalid model URL");
        return;
    }
    if (!build_ane_model_from_url(resolved_url, nil, &slot->model, slot->err, sizeof(slot->err))) {
        return;
    }
    if (verify_ane) {
        FireAneArtifactStamp loaded_stamp;
        memset(&loaded_stamp, 0, sizeof(loaded_stamp));
        int ok = 0;
        if (slot->stamp.has_digest) {
            uint8_t loaded_digest[CC_SHA256_DIGEST_LENGTH];
            ok = compute_mlmodelc_mil_digest_dir(dir, loaded_digest, &loaded_stamp);
        } else {
            ok = capture_artifact_stamp_dir(dir, &loaded_stamp);
        }
        if (!ok || !artifact_stamps_equal(&slot->stamp, &loaded_stamp)) {
            release_model_slot(&slot->model);
            slot->ok = 0;
            snprintf(slot->err, sizeof(slot->err),
                     "ANE verify failed: model artifact mutated before load");
            return;
        }
    }
    slot->ok = 1;
}

static uint64_t preload_fane_batch(FireAneState *st, const FireFaneHeader *h,
                                   const uint8_t *spec, uint64_t spec_len) API_AVAILABLE(macos(26.0)) {
    uint32_t n_keys = h->reserved;
    if (!n_keys || n_keys > FIRE_ANE_MAX_MODELS) {
        fire_metal_set_err("FANE PRELOAD_BATCH n_keys out of range"); return 0;
    }
    if (!h->cache_dir_len || h->cache_dir_len > 1024) {
        fire_metal_set_err("FANE PRELOAD_BATCH requires non-empty cache_dir"); return 0;
    }
    uint64_t keys_off = FIRE_FANE_HDR_BYTES + (uint64_t)h->cache_dir_len;
    if (keys_off > spec_len || (uint64_t)n_keys * 8ull > spec_len - keys_off) {
        fire_metal_set_err("FANE PRELOAD_BATCH keys array out of bounds"); return 0;
    }
    NSString *cDir = [[NSString alloc] initWithBytes:spec + FIRE_FANE_HDR_BYTES length:h->cache_dir_len encoding:NSUTF8StringEncoding];
    if (!cDir) { fire_metal_set_err("FANE invalid UTF-8 cache_dir"); return 0; }

    clear_preloads(st);

    FireAnePreloadSlot *slots = (FireAnePreloadSlot *)calloc(n_keys, sizeof(FireAnePreloadSlot));
    if (!slots) { fire_metal_set_err("OOM FANE preload slots"); return 0; }

    // Phase 1 (caller thread only): resolve cached paths once before verification/workers.
    NSFileManager *fm = [NSFileManager defaultManager];
    const uint8_t *keys_ptr = spec + keys_off;
    size_t n_valid = 0;
    for (uint32_t i = 0; i < n_keys; ++i) {
        uint64_t k = 0;
        memcpy(&k, keys_ptr + (size_t)i * 8u, 8u);
        NSString *cPath = [cDir stringByAppendingPathComponent:
            [NSString stringWithFormat:@"fane_%016llx.mlmodelc", (unsigned long long)k]];
        BOOL isDir = NO;
        if ([fm fileExistsAtPath:cPath isDirectory:&isDir] && isDir) {
            NSString *rdir = resolve_mlmodelc_dir([NSURL fileURLWithPath:cPath isDirectory:YES]);
            if (rdir && rdir.length > 0) {
                slots[i].key = k;
                slots[i].path = cPath;
                slots[i].resolved_dir = rdir;
                slots[i].url = [NSURL fileURLWithPath:rdir isDirectory:YES];
                n_valid++;
            }
        }
    }

    if (n_valid == 0) {
        free(slots);
        return 0;
    }

    // Phase 2A (caller thread, when VERIFY_ANE): serialized MLComputePlan verification
    // BEFORE any MLModel loads to avoid concurrent MLModel/MLComputePlan contention.
    int verify_ane = (h->flags & FIRE_FANE_FLAG_VERIFY_ANE) != 0;
    size_t n_to_load = n_valid;
    int stalled = 0;
    if (verify_ane) {
        n_to_load = 0;
        for (uint32_t i = 0; i < n_keys; ++i) {
            if (!slots[i].resolved_dir) continue;
            if (stalled) {
                snprintf(slots[i].err, sizeof(slots[i].err),
                         "ANE verify failed: previous MLComputePlan load stalled");
                continue;
            }
            @autoreleasepool {
                int slot_stalled = 0;
                if (verify_ane_compute_plan_dir(slots[i].resolved_dir, nil, NULL,
                                                slots[i].err, sizeof(slots[i].err),
                                                &slot_stalled, &slots[i].stamp)) {
                    slots[i].verified = 1;
                    n_to_load++;
                } else if (slot_stalled) {
                    stalled = 1;
                }
            }
        }
    }

    // Phase 2B (workers): strictly thread-safe parallel CoreML MLModel loads
    // into disjoint slots[idx] (verified slots only when VERIFY_ANE is enabled;
    // skipped completely if Phase 2A observed an MLComputePlan stall).
    if (n_to_load > 0 && !stalled) {
        size_t n_workers = (n_to_load < (size_t)FIRE_ANE_PRELOAD_WORKERS) ? n_to_load : (size_t)FIRE_ANE_PRELOAD_WORKERS;
        if (n_workers <= 1) {
            for (uint32_t i = 0; i < n_keys; ++i) {
                if (!slots[i].url || (verify_ane && !slots[i].verified)) continue;
                @autoreleasepool {
                    load_preload_slot(&slots[i], verify_ane);
                }
            }
        } else {
            _Atomic size_t next_idx = 0;
            _Atomic size_t *next_ptr = &next_idx;
            dispatch_queue_t q = dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE, 0);
            dispatch_apply(n_workers, q, ^(size_t worker_id) {
                (void)worker_id;
                while (1) {
                    size_t idx = atomic_fetch_add_explicit(next_ptr, 1, memory_order_relaxed);
                    if (idx >= (size_t)n_keys) break;
                    if (!slots[idx].url || (verify_ane && !slots[idx].verified)) continue;
                    @autoreleasepool {
                        load_preload_slot(&slots[idx], verify_ane);
                    }
                }
            });
        }
    }

    // Phase 3 (caller thread only): commit loaded models and terminal verification failures
    // to st->preloads[] and clean up. Return ONLY the count of successfully loaded MLModels.
    int out_cnt = 0;
    int loaded_cnt = 0;
    char first_err[512] = {0};
    for (uint32_t i = 0; i < n_keys; ++i) {
        if (slots[i].ok && out_cnt < FIRE_ANE_MAX_MODELS) {
            st->preloads[out_cnt].key = slots[i].key;
            st->preloads[out_cnt].path = slots[i].path;
            st->preloads[out_cnt].model = slots[i].model;
            st->preloads[out_cnt].verified = slots[i].verified;
            st->preloads[out_cnt].verify_failed = 0;
            st->preloads[out_cnt].err[0] = '\0';
            out_cnt++;
            loaded_cnt++;
        } else {
            if (slots[i].ok) {
                release_model_slot(&slots[i].model);
            }
            if (slots[i].err[0] && !first_err[0]) {
                memcpy(first_err, slots[i].err, sizeof(first_err));
            }
            if (verify_ane && !slots[i].ok && slots[i].err[0] && out_cnt < FIRE_ANE_MAX_MODELS) {
                st->preloads[out_cnt].key = slots[i].key;
                st->preloads[out_cnt].path = slots[i].path;
                st->preloads[out_cnt].model = (FireAneModel){0};
                st->preloads[out_cnt].verified = 0;
                st->preloads[out_cnt].verify_failed = 1;
                memcpy(st->preloads[out_cnt].err, slots[i].err, sizeof(st->preloads[out_cnt].err));
                st->preloads[out_cnt].err[sizeof(st->preloads[out_cnt].err) - 1] = '\0';
                out_cnt++;
            }
        }
        slots[i].model = (FireAneModel){0};
        slots[i].path = nil;
        slots[i].resolved_dir = nil;
        slots[i].url = nil;
    }
    free(slots);
    st->preload_cnt = out_cnt;
    if (loaded_cnt == 0 && first_err[0]) fire_metal_set_err(first_err);
    return (uint64_t)loaded_cnt;
}

static const void *resolve_weight(FireMetalCtx *c, uint64_t ctx, const uint8_t *spec, uint64_t spec_len,
                                  uint32_t buf_h, uint64_t off, uint64_t need) API_AVAILABLE(macos(26.0)) {
    if (buf_h == 0) {
        if (off > spec_len || need > spec_len - off) { fire_metal_set_err("FANE inline weight out of bounds"); return NULL; }
        return spec + off;
    }
    if (!fire_metal_get_buf_ctx(ctx, buf_h, off, need) || c->buf_private[buf_h]) {
        fire_metal_set_err("FANE weight Metal buffer invalid or private"); return NULL;
    }
    return (const uint8_t *)c->bufs[buf_h].contents + off;
}

static uint64_t load_fane_spec(FireMetalCtx *c, FireAneState *st, uint64_t ctx,
                               const uint8_t *spec, uint64_t spec_len) API_AVAILABLE(macos(26.0)) {
    if (spec_len < FIRE_FANE_HDR_BYTES) { fire_metal_set_err("FANE descriptor truncated"); return 0; }
    FireFaneHeader h; memcpy(&h, spec, sizeof(h));
    if (h.version != FIRE_FANE_VERSION_SWIGLU_W8 || !h.H || !h.F || !h.S) {
        fire_metal_set_err("FANE unsupported version or zero dimension"); return 0;
    }
    if (h.cache_dir_len > 1024 || FIRE_FANE_HDR_BYTES + (uint64_t)h.cache_dir_len > spec_len) {
        fire_metal_set_err("FANE cache_dir_len out of bounds"); return 0;
    }
    if (h.flags & FIRE_FANE_FLAG_PRELOAD_BATCH) return preload_fane_batch(st, &h, spec, spec_len);
    int verify_ane = (h.flags & FIRE_FANE_FLAG_VERIFY_ANE) != 0;
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *cDir = nil, *cPath = nil;
    if (h.cache_dir_len > 0) {
        cDir = [[NSString alloc] initWithBytes:spec + FIRE_FANE_HDR_BYTES length:h.cache_dir_len encoding:NSUTF8StringEncoding];
        if (!cDir) { fire_metal_set_err("FANE invalid UTF-8 cache_dir"); return 0; }
        cPath = [cDir stringByAppendingPathComponent:[NSString stringWithFormat:@"fane_%016llx.mlmodelc", (unsigned long long)h.cache_key]];
    }
    if (h.flags & FIRE_FANE_FLAG_FORCE_RECOMPILE) {
        invalidate_preloads_for_key(st, h.cache_key, cPath);
    }
    if (cPath && !(h.flags & FIRE_FANE_FLAG_FORCE_RECOMPILE)) {
        int verify_failed = 0;
        uint64_t pre = claim_preloaded_model(st, h.cache_key, cPath, verify_ane, &verify_failed);
        if (pre) return pre;
        if (verify_failed) return 0;
    }
    BOOL isDir = NO, cached = (cPath && [fm fileExistsAtPath:cPath isDirectory:&isDir] && isDir);
    if (h.flags & FIRE_FANE_FLAG_CACHE_ONLY) return cached ? register_mlmodel(st, [NSURL fileURLWithPath:cPath], nil, verify_ane) : 0;
    if (cached && !(h.flags & FIRE_FANE_FLAG_FORCE_RECOMPILE)) return register_mlmodel(st, [NSURL fileURLWithPath:cPath], nil, verify_ane);

    uint64_t fh = (uint64_t)h.F * (uint64_t)h.H, sf = (uint64_t)h.F * 2ull, sh = (uint64_t)h.H * 2ull;
    if ((h.wg_buf_h | h.sg_buf_h | h.wu_buf_h | h.su_buf_h | h.wd_buf_h | h.sd_buf_h) && !fire_sys_metal_sync(ctx)) return 0;
    const void *wg = resolve_weight(c, ctx, spec, spec_len, h.wg_buf_h, h.wg_off, fh),
               *sg = resolve_weight(c, ctx, spec, spec_len, h.sg_buf_h, h.sg_off, sf),
               *wu = resolve_weight(c, ctx, spec, spec_len, h.wu_buf_h, h.wu_off, fh),
               *su = resolve_weight(c, ctx, spec, spec_len, h.su_buf_h, h.su_off, sf),
               *wd = resolve_weight(c, ctx, spec, spec_len, h.wd_buf_h, h.wd_off, fh),
               *sd = resolve_weight(c, ctx, spec, spec_len, h.sd_buf_h, h.sd_off, sh);
    if (!wg || !sg || !wu || !su || !wd || !sd) return 0;

    NSError *err = nil;
    if (cDir && ![fm createDirectoryAtPath:cDir withIntermediateDirectories:YES attributes:nil error:&err]) {
        fire_metal_set_errf("FANE mkdir cache_dir failed: %s", err.localizedDescription.UTF8String ?: "error"); return 0;
    }
    NSString *pkg = [(cDir ?: NSTemporaryDirectory()) stringByAppendingPathComponent:
        [NSString stringWithFormat:@".fane_tmp_%d_%llu.mlpackage", (int)getpid(), (unsigned long long)(++st->tmp_counter)]];
    if (!fire_ane_build_swiglu_w8_pkg(pkg.UTF8String, (int64_t)h.S, (int64_t)h.H, (int64_t)h.F,
            wg, sg, wu, su, wd, sd, (h.flags & FIRE_FANE_FLAG_BLOCKWISE) != 0,
            (h.flags & FIRE_FANE_FLAG_UNSCALED) != 0, (h.flags & FIRE_FANE_FLAG_COMPACT_SILU) != 0)) {
        [fm removeItemAtPath:pkg error:nil]; fire_metal_set_err("FANE failed writing .mlpackage"); return 0;
    }
    NSURL *comp = [MLModel compileModelAtURL:[NSURL fileURLWithPath:pkg] error:&err];
    [fm removeItemAtPath:pkg error:nil];
    if (!comp) { fire_metal_set_errf("CoreML compile failed: %s", err.localizedDescription.UTF8String ?: "error"); return 0; }
    if (cPath) {
        if (h.flags & FIRE_FANE_FLAG_FORCE_RECOMPILE) [fm removeItemAtPath:cPath error:nil];
        NSURL *dst = [NSURL fileURLWithPath:cPath];
        if (![fm moveItemAtURL:comp toURL:dst error:&err]) {
            [fm removeItemAtURL:comp error:nil];
            if (!([fm fileExistsAtPath:cPath isDirectory:&isDir] && isDir)) {
                fire_metal_set_errf("FANE cache move failed: %s", err.localizedDescription.UTF8String ?: "error"); return 0;
            }
        }
        return register_mlmodel(st, dst, nil, verify_ane);
    }
    return register_mlmodel(st, comp, comp.path, verify_ane);
}

uint64_t fire_sys_metal_ane_load(uint64_t ctx, uint64_t spec_h, uint64_t spec_off, uint64_t spec_len) {
    if (@available(macOS 26.0, *)) { @autoreleasepool {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        FireAneState *st = c ? ane_ensure_state(c) : NULL;
        if (!st) return 0;
        uint64_t slen = fire_sys_store_len(spec_h);
        if (!spec_len || spec_off > slen || spec_len > slen - spec_off) {
            fire_metal_set_err("Metal.aneLoad spec range out of bounds"); return 0;
        }
        const uint8_t *spec = (const uint8_t *)fire_sys_store_ptr(spec_h, spec_off, spec_len, 0);
        uint32_t magic = 0;
        if (spec_len >= 4) memcpy(&magic, spec, 4);
        if (magic == FIRE_FANE_MAGIC) return load_fane_spec(c, st, ctx, spec, spec_len);

        char path[4096];
        if (!fire_sys_store_cstr(spec_h, spec_off, spec_len, path, sizeof(path))) {
            fire_metal_set_err("Invalid CoreML model path"); return 0;
        }
        NSURL *url = [NSURL fileURLWithPath:[NSString stringWithUTF8String:path]];
        NSString *tempPath = nil;
        if (spec_len >= 10 && memcmp(path + spec_len - 10, ".mlpackage", 10) == 0) {
            NSError *err = nil;
            NSURL *comp = [MLModel compileModelAtURL:url error:&err];
            if (!comp) { fire_metal_set_errf("CoreML compile failed (%s): %s", path, err.localizedDescription.UTF8String ?: "error"); return 0; }
            url = comp; tempPath = comp.path;
        }
        return register_mlmodel(st, url, tempPath, 0);
    }}
    return 0;
}

uint64_t fire_sys_metal_ane_alloc_buf(uint64_t ctx, uint64_t width, uint64_t height, uint64_t dtype) {
    if (@available(macOS 26.0, *)) { @autoreleasepool {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        FireAneState *st = c ? ane_ensure_state(c) : NULL;
        if (!st) return 0;
        if (!width || !height || dtype > 1) { fire_metal_set_err("aneAllocBuf invalid width/height/dtype"); return 0; }
        OSType fmt = (dtype == 1) ? kCVPixelFormatType_OneComponent8 : kCVPixelFormatType_OneComponent16Half;
        NSDictionary *attrs = @{ (id)kCVPixelBufferIOSurfacePropertiesKey: @{}, (id)kCVPixelBufferBytesPerRowAlignmentKey: @64 };
        CVPixelBufferRef pb = NULL;
        CVReturn rc = CVPixelBufferCreate(kCFAllocatorDefault, (size_t)width, (size_t)height, fmt, (__bridge CFDictionaryRef)attrs, &pb);
        if (rc != kCVReturnSuccess || !pb) {
            fire_metal_set_errf("CVPixelBufferCreate(%llu x %llu) failed: %d", (unsigned long long)width, (unsigned long long)height, (int)rc);
            return 0;
        }
        IOSurfaceRef surf = CVPixelBufferGetIOSurface(pb);
        void *base = surf ? IOSurfaceGetBaseAddress(surf) : NULL;
        size_t allocSz = surf ? IOSurfaceGetAllocSize(surf) : 0;
        NSArray<NSNumber *> *defShape = @[@1, @(height), @1, @(width)];
        MLMultiArray *arr = [[MLMultiArray alloc] initWithPixelBuffer:CVPixelBufferRetain(pb) shape:defShape];
        if (!surf || !base || !allocSz || !arr) {
            if (!arr) CVPixelBufferRelease(pb);
            CVPixelBufferRelease(pb); fire_metal_set_err("aneAllocBuf IOSurface/MLMultiArray failed"); return 0;
        }
        id<MTLBuffer> mtlBuf = [c->device newBufferWithBytesNoCopy:base length:allocSz options:MTLResourceStorageModeShared deallocator:nil];
        uint64_t slot = mtlBuf ? fire_metal_register_buffer(c, mtlBuf, allocSz) : 0;
        if (!slot) { arr = nil; CVPixelBufferRelease(pb); if (!mtlBuf) fire_metal_set_err("aneAllocBuf newBufferWithBytesNoCopy failed"); return 0; }
        c->buf_mapped[slot] = 1;
        st->bufs[slot] = (FireAneBuf){ pb, arr, defShape, width, height, (uint32_t)dtype };
        return slot;
    }}
    return 0;
}

static MLMultiArray *prepare_array(FireAneState *st, uint32_t buf_h, FireAneBuf *ab,
                                   NSArray<NSNumber *> *wantShape) API_AVAILABLE(macos(26.0)) {
    if (wantShape.count > 0) {
        uint64_t w = wantShape.lastObject.unsignedLongLongValue, h = 1;
        for (NSUInteger i = 0; i + 1 < wantShape.count; ++i) h *= wantShape[i].unsignedLongLongValue;
        if (w != ab->width || h != ab->height) {
            fire_metal_set_errf("aneSubmit shape mismatch: buf=(%llu x %llu) model=(%llu x %llu)",
                                (unsigned long long)ab->width, (unsigned long long)ab->height, (unsigned long long)w, (unsigned long long)h);
            return nil;
        }
        if (!ab->arr || ![ab->shape isEqualToArray:wantShape]) {
            MLMultiArray *na = [[MLMultiArray alloc] initWithPixelBuffer:CVPixelBufferRetain(ab->pb) shape:wantShape];
            if (!na) { CVPixelBufferRelease(ab->pb); fire_metal_set_err("aneSubmit MLMultiArray reshape failed"); return nil; }
            ab->arr = na; ab->shape = wantShape;
            invalidate_bind_cache_for_buf(st, buf_h);
        }
    }
    return ab->arr;
}

uint64_t fire_sys_metal_ane_submit(uint64_t ctx, uint64_t ane_h, uint64_t bind_store,
                                   uint64_t bind_off, uint64_t bind_count, uint64_t wait_gpu) {
    if (@available(macOS 26.0, *)) { @autoreleasepool {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        FireAneState *st = c ? (FireAneState *)c->ane_state : NULL;
        if (!st || !ane_h || ane_h >= FIRE_ANE_MAX_MODELS || !st->models[ane_h].model) {
            fire_metal_set_err("aneSubmit invalid context or model handle"); return 0;
        }
        uint64_t slen = fire_sys_store_len(bind_store), need = bind_count * FIRE_ANE_BIND_BYTES;
        if (!bind_count || bind_count > FIRE_ANE_MAX_BINDS || bind_off > slen || need > slen - bind_off) {
            fire_metal_set_err("aneSubmit invalid bindCount or store bounds"); return 0;
        }
        const uint8_t *binds = (const uint8_t *)fire_sys_store_ptr(bind_store, bind_off, need, 0);
        FireAneModel *m = &st->models[ane_h];
        MLDictionaryFeatureProvider *inProv = nil;
        MLPredictionOptions *opts = nil;

        // Fast 2-slot cache for standard 1-in/1-out (idx=0 in, idx=0 out) submits.
        if (bind_count == 2 && m->in_names.count >= 1 && m->out_names.count >= 1) {
            uint32_t b0 = 0, o0 = 0, b1 = 0, o1 = 0;
            uint64_t i0 = 0, i1 = 0;
            memcpy(&b0, binds, 4); memcpy(&o0, binds + 4, 4); memcpy(&i0, binds + 8, 8);
            memcpy(&b1, binds + 16, 4); memcpy(&o1, binds + 20, 4); memcpy(&i1, binds + 24, 8);
            uint32_t in_bh = 0, out_bh = 0;
            if (o0 == 0 && i0 == 0 && o1 == 1 && i1 == 0) { in_bh = b0; out_bh = b1; }
            else if (o0 == 1 && i0 == 0 && o1 == 0 && i1 == 0) { in_bh = b1; out_bh = b0; }
            if (in_bh && out_bh && in_bh < FIRE_METAL_MAX_BUFS && out_bh < FIRE_METAL_MAX_BUFS &&
                st->bufs[in_bh].pb && st->bufs[out_bh].pb) {
                MLMultiArray *inArr = prepare_array(st, in_bh, &st->bufs[in_bh], m->in_shapes[0]);
                MLMultiArray *outArr = inArr ? prepare_array(st, out_bh, &st->bufs[out_bh], m->out_shapes[0]) : nil;
                if (!inArr || !outArr) return 0;
                for (int k = 0; k < 2; ++k) {
                    if (m->bind_cache[k].in_buf_h == in_bh && m->bind_cache[k].out_buf_h == out_bh &&
                        m->bind_cache[k].in_arr == inArr && m->bind_cache[k].out_arr == outArr &&
                        m->bind_cache[k].in_prov && m->bind_cache[k].opts) {
                        inProv = m->bind_cache[k].in_prov;
                        opts = m->bind_cache[k].opts;
                        break;
                    }
                }
                if (!inProv) {
                    NSError *err = nil;
                    inProv = [[MLDictionaryFeatureProvider alloc] initWithDictionary:@{ m->in_names[0]: inArr } error:&err];
                    if (!inProv) { fire_metal_set_errf("aneSubmit feature provider failed: %s", err.localizedDescription.UTF8String ?: "error"); return 0; }
                    opts = [[MLPredictionOptions alloc] init];
                    opts.outputBackings = @{ m->out_names[0]: outArr };
                    int slot = (int)(m->bind_cache_next & 1u);
                    m->bind_cache[slot].in_buf_h = in_bh;
                    m->bind_cache[slot].out_buf_h = out_bh;
                    m->bind_cache[slot].in_arr = inArr;
                    m->bind_cache[slot].out_arr = outArr;
                    m->bind_cache[slot].in_prov = inProv;
                    m->bind_cache[slot].opts = opts;
                    m->bind_cache_next ^= 1u;
                }
            }
        }

        if (!inProv) {
            NSMutableDictionary<NSString *, id> *inD = [NSMutableDictionary dictionary], *outD = [NSMutableDictionary dictionary];
            for (uint64_t i = 0; i < bind_count; ++i) {
                uint32_t buf_h = 0, is_out = 0; uint64_t idx = 0;
                memcpy(&buf_h, binds + i * 16, 4); memcpy(&is_out, binds + i * 16 + 4, 4); memcpy(&idx, binds + i * 16 + 8, 8);
                if (!buf_h || buf_h >= FIRE_METAL_MAX_BUFS || !st->bufs[buf_h].pb || is_out > 1) {
                    fire_metal_set_err("aneSubmit invalid ANE buffer handle or direction"); return 0;
                }
                NSArray<NSString *> *names = is_out ? m->out_names : m->in_names;
                NSArray<NSArray<NSNumber *> *> *shapes = is_out ? m->out_shapes : m->in_shapes;
                if (idx >= names.count) { fire_metal_set_err("aneSubmit feature slot_idx out of range"); return 0; }
                MLMultiArray *arr = prepare_array(st, buf_h, &st->bufs[buf_h], shapes[(NSUInteger)idx]);
                if (!arr) return 0;
                (is_out ? outD : inD)[names[(NSUInteger)idx]] = arr;
            }

            NSError *err = nil;
            inProv = [[MLDictionaryFeatureProvider alloc] initWithDictionary:inD error:&err];
            if (!inProv) { fire_metal_set_errf("aneSubmit feature provider failed: %s", err.localizedDescription.UTF8String ?: "error"); return 0; }
            opts = [[MLPredictionOptions alloc] init];
            if (outD.count > 0) opts.outputBackings = outD;
        }

        uint64_t waitVal = 0;
        if (wait_gpu != 0) {
            int had_open = (c->active_slot >= 0);
            if (had_open && !fire_metal_commit(c)) return 0;
            waitVal = c->seq;
            if (had_open) c->ordered = 1;
        }

        uint64_t jseq = st->job_seq + 1;
        FireAneJob *job = &st->jobs[(jseq - 1) % FIRE_ANE_MAX_JOBS];
        if (job->seq && !job->waited) {
            if (!drain_job(job)) return 0;
            if (!job->ok) { fire_metal_set_err(job->err[0] ? job->err : "ANE prediction failed"); return 0; }
        }
        st->job_seq = jseq;
        if (!job->sem) job->sem = dispatch_semaphore_create(0);
        job->seq = jseq; job->ane_h = ane_h; job->waited = 0; job->ok = 0; job->err[0] = '\0';

        MLModel *model = m->model;
        void (^runJob)(void) = ^{ @autoreleasepool {
            NSError *perr = nil;
            if ([model predictionFromFeatures:inProv options:opts error:&perr]) {
                job->ok = 1;
            } else {
                job->ok = 0;
                snprintf(job->err, sizeof(job->err), "%s", perr.localizedDescription.UTF8String ?: "CoreML prediction failed");
            }
            atomic_store_explicit(&job->done_seq, jseq, memory_order_release);
            while (1) {
                uint64_t next = st->contiguous_done + 1;
                FireAneJob *nj = &st->jobs[(next - 1) % FIRE_ANE_MAX_JOBS];
                if (atomic_load_explicit(&nj->done_seq, memory_order_acquire) != next) break;
                st->contiguous_done = next;
            }
            st->done_event.signaledValue = st->contiguous_done;
            dispatch_semaphore_signal(job->sem);
        }};
        if (waitVal > 0 && c->event.signaledValue < waitVal) {
            [c->event notifyListener:st->ev_listener atValue:waitVal block:^(id<MTLSharedEvent> e, uint64_t v) { (void)e; (void)v; runJob(); }];
        } else {
            dispatch_async(st->ane_queue, runJob);
        }
        return jseq;
    }}
    return 0;
}

uint64_t fire_sys_metal_ane_wait(uint64_t ctx, uint64_t job_h, uint64_t mode) {
    if (@available(macOS 26.0, *)) {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        FireAneState *st = c ? (FireAneState *)c->ane_state : NULL;
        if (!st || !job_h || job_h > st->job_seq) { fire_metal_set_err("aneWait invalid job handle"); return 0; }
        FireAneJob *job = &st->jobs[(job_h - 1) % FIRE_ANE_MAX_JOBS];
        if (mode == 0) {
            if (job->seq != job_h) return 1;
            if (!drain_job(job)) return 0;
            if (!job->ok) { fire_metal_set_err(job->err[0] ? job->err : "ANE prediction failed"); return 0; }
            return 1;
        }
        if (mode == 1) {
            int had_open = (c->active_slot >= 0);
            return (uint64_t)ane_wait_gpu_cb(c, job_h, had_open);
        }
        fire_metal_set_err("aneWait mode must be 0 (CPU) or 1 (GPU)"); return 0;
    }
    return 0;
}

uint64_t fire_sys_metal_ane_free(uint64_t ctx, uint64_t ane_h) {
    if (@available(macOS 26.0, *)) { @autoreleasepool {
        FireMetalCtx *c = fire_metal_get_ctx(ctx);
        FireAneState *st = c ? (FireAneState *)c->ane_state : NULL;
        if (!st || !ane_h || ane_h >= FIRE_ANE_MAX_MODELS || !st->models[ane_h].model) return 0;
        for (int i = 0; i < FIRE_ANE_MAX_JOBS; ++i)
            if (st->jobs[i].seq && st->jobs[i].ane_h == ane_h && !st->jobs[i].waited && !drain_job(&st->jobs[i])) return 0;
        release_model_slot(&st->models[ane_h]);
        return 1;
    }}
    return 0;
}
