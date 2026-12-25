#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Run NativeLegacyDisplay's actual multi-layer methods (directSlot, directToBoot,
validateSwapMultiLayer, kickOnceMultiLayer, latchTick, slot pinning, and SMMU slot mask
isolation) under ASan/UBSan."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

repo = Path(sys.argv[1]).resolve().parent if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
source = Path(sys.argv[1]) if len(sys.argv) > 1 else repo / 'NativeLegacyDisplay.cpp'
text = source.read_text()

def extract(start_marker, end_marker):
    if start_marker not in text:
        raise SystemExit(f'FAIL: missing {start_marker!r}')
    s = text.index(start_marker)
    if end_marker not in text[s:]:
        raise SystemExit(f'FAIL: missing {end_marker!r} after {start_marker!r}')
    e = text.index(end_marker, s)
    return text[s:e].replace(' override', '')

ml_types_and_helpers = extract('    struct MultiLayerLayerPlan {', '    IOMemoryMap *mdpMap=nullptr;')
hw_vblank_method = extract('    void hwVblankTick() {', '    static constexpr uint32_t kVig[2]=')
flip_layers_method = extract('    // Multi-layer DPU backend flip:', '    static bool validUbwcCoverage(')
direct_slot_method = extract('    static bool validUbwcCoverage(', '    // Multi-layer GPU fence wait')
fence_tick_method = extract('    void fenceTick(bool fromIrq=false) {', '    void flipStagedNow() {')
latch_tick_method = extract('    void latchTick() {', '    // Back to the boot loader')
direct_to_boot_method = extract('    void directToBoot() {', '    bool vsyncWanted() const {')
vsync_tick_method = extract('    void vsyncTick() {', '    void startVsync() {')
kick_ml_method = extract('    // Multi-layer direct scanout execution path.', '    void kickOnce() {')
validate_ml_method = extract('    bool mlBuildSwapPlan(', '    bool validateSwap(')

methods_code = '\n'.join([
    ml_types_and_helpers,
    hw_vblank_method,
    flip_layers_method,
    direct_slot_method,
    fence_tick_method,
    latch_tick_method,
    direct_to_boot_method,
    vsync_tick_method,
    kick_ml_method,
    validate_ml_method,
]).replace('__asm__ volatile("dsb sy" ::: "memory");', '')

harness = r'''
#include "NativeLegacyRequest.h"
#include "NativeDpuBackend.h"
#include "NativeGOPWire.h"
#include "NativeLatchSchedule.h"
#include "NativeScanReturn.h"
#include "NativeSnapshotPin.h"
#include "NativeTimedPresent.h"
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

using IOReturn = int32_t;
using IOByteCount = uint64_t;
using IOInterruptState = int;
using addr64_t = uint64_t;
struct IOSimpleLock { int dummy; };

static constexpr IOReturn kIOReturnSuccess = 0;
static constexpr IOReturn kIOReturnBadArgument = -536870206;
static constexpr IOReturn kIOReturnNoMemory = -536870211;
static constexpr IOReturn kIOReturnNotReady = -536870184;
static constexpr uint32_t kIOMemoryMapperNone = 0;

static constexpr unsigned kRequestRect0 = 17, kRequestRect1 = 81;
static constexpr unsigned kRequestMasks = 1144, kRequestOptions = 1156, kRequestDims = 1168;
static constexpr unsigned kRequestSurfaces = 3336;
#if defined(NATIVE_LEGACY_MACOS) && NATIVE_LEGACY_MACOS
static constexpr unsigned kRequestSwapInfoA = 1200;
static uint32_t native_legacy_frame_lag[8];
static uint64_t mach_continuous_time() { return 0; }
#endif

struct IOLock { int dummy; };
static void IOLockLock(IOLock *) {}
static void IOLockUnlock(IOLock *) {}
static IOLock *gPhase1LatchLock = nullptr;
struct Phase1DisplayLatchRecord {
    uint64_t latch_confirm_us, flip_submit_us, validated_us, content_hash64;
    uint32_t content_gen, obs5_frame_id, fence_wait_us;
    uint16_t vsync_hz;
    uint8_t slot, flags;
};
struct Phase1E1Record {
    uint64_t flip_submit_us, flush_cleared_us;
    uint32_t validated_delta_us, fence_start_delta_us, surf_wait_us, global_wait_us;
    uint32_t global_target, surf_target0, surf_target1;
    uint16_t flags, slot;
};
static constexpr uint32_t kPhase1LatchRingCap = 16;
static constexpr uint32_t kPhase1E1RingCap = 16;
static Phase1DisplayLatchRecord *gPhase1LatchRing = nullptr;
static Phase1E1Record *gPhase1E1Ring = nullptr;
static uint64_t gPhase1LatchWritten = 0, gPhase1E1Written = 0;
struct Phase1Write { Phase1Write() {} ~Phase1Write() {} };
static void obsInc(unsigned, uint64_t = 1) {}
static void obsSet(unsigned, uint64_t) {}
static uint64_t native_legacy_latch_stats[3];
enum { GpuTraceDisplayLatch = 21 };
template <class... Args> static void gpuTraceEvent(unsigned, unsigned, Args...) {}
static unsigned native_legacy_refresh_hz() { return 120u; }

static IOInterruptState IOSimpleLockLockDisableInterrupt(IOSimpleLock *) { return 0; }
static void IOSimpleLockUnlockEnableInterrupt(IOSimpleLock *, IOInterruptState) {}

struct OriginalLegacySwapRequest {
    unsigned char raw[4096];
};

struct PE_Video {
    uint64_t v_baseAddr;
    uint64_t v_rowBytes;
    uint64_t v_width;
    uint64_t v_height;
    uint64_t v_depth;
    uint64_t v_display;
    uint64_t v_rotate;
};

struct OSObject {
    const char *cls;
    unsigned retains = 1;
    explicit OSObject(const char *c) : cls(c) {}
    bool metaCast(const char *name) const { return cls && std::strcmp(cls, name) == 0; }
    void retain() { ++retains; }
    void release() { assert(retains > 0); --retains; }
};
#define OSSafeReleaseNULL(p) do { if (p) { (p)->release(); (p) = nullptr; } } while (0)

struct IOMemoryMap {
    void *va;
    uint64_t pa;
    uint64_t len;
    uint64_t getVirtualAddress() const { return reinterpret_cast<uintptr_t>(va); }
    uint64_t getPhysicalAddress() const { return pa; }
    uint64_t getLength() const { return len; }
};

struct IOMemoryDescriptor : OSObject {
    uint64_t basePa;
    uint64_t len;
    int prepared = 0;
    IOMemoryDescriptor(uint64_t pa, uint64_t l) : OSObject("IOMemoryDescriptor"), basePa(pa), len(l) {}
    uint64_t getLength() const { return len; }
    IOReturn prepare() { ++prepared; return kIOReturnSuccess; }
    IOReturn complete() { assert(prepared > 0); --prepared; return kIOReturnSuccess; }
    addr64_t getPhysicalSegment(IOByteCount off, IOByteCount *outLen, uint32_t) const {
        if (off >= len) { *outLen = 0; return 0; }
        *outLen = len - off;
        return basePa + off;
    }
};

struct FakeSurface : OSObject {
    IOMemoryDescriptor *mem;
    uint64_t w, h, stride, alloc;
    uint32_t fmt, planes;
    FakeSurface(IOMemoryDescriptor *m, uint64_t ww, uint64_t hh, uint64_t st, uint64_t al, uint32_t f, uint32_t pl)
        : OSObject("IOSurface"), mem(m), w(ww), h(hh), stride(st), alloc(al), fmt(f), planes(pl) {}
};

static IOMemoryDescriptor *native_legacy_surface_descriptor(OSObject *o) { return static_cast<FakeSurface *>(o)->mem; }
static uint64_t native_legacy_surface_width(OSObject *o) { return static_cast<FakeSurface *>(o)->w; }
static uint64_t native_legacy_surface_height(OSObject *o) { return static_cast<FakeSurface *>(o)->h; }
static uint64_t native_legacy_surface_stride(OSObject *o) { return static_cast<FakeSurface *>(o)->stride; }
static uint64_t native_legacy_surface_allocation(OSObject *o) { return static_cast<FakeSurface *>(o)->alloc; }
static uint32_t native_legacy_surface_format(OSObject *o) { return static_cast<FakeSurface *>(o)->fmt; }
static uint32_t native_legacy_surface_planes(OSObject *o) { return static_cast<FakeSurface *>(o)->planes; }
static uint64_t nativeSurfaceStride(OSObject *o) { return native_legacy_surface_stride(o); }
static bool nativeBgra(uint32_t f, uint32_t p) { return (f == 0x42475241U && !p) || (f == 0x26424741U && p <= 1); }
static bool nativeHalf(uint32_t f, uint32_t p) { return f == 0x52476841U && !p; }
static bool nativeScanoutFormat(uint32_t f, uint32_t p) { return nativeBgra(f, p) || nativeHalf(f, p); }
static bool nativeDirectRgbFormat(uint32_t f, uint32_t p, bool a10, bool a16) {
    return nativeBgra(f, p) || (a10 && f == native_dpu::kFmtL10r && !p) || (a16 && nativeHalf(f, p));
}
static uint8_t nativeReadSurfaceTransfer(OSObject *, uint32_t, uint32_t) { return 0; }
static bool nativeReadSurfaceVideo(OSObject *, uint32_t, const native_dpu::Geometry &, native_dpu::VideoInfo &) { return false; }

static uint32_t native_legacy_formats[10];
static uint32_t native_legacy_swapstat[16];
static uint32_t native_legacy_direct[14];
static uint64_t native_legacy_e1_stats[16];
static uint32_t native_legacy_panel_off;
static bool gPanelBlanked = false;
static const NativeDpuBackendOps *gDpuBackendOps = nullptr;
static PE_Video gVideo = {};
static uint32_t gMappedSlotMask = 0;
static uint32_t gLastBootFlipIova = 0, gLastBootFlipStride = 0;
static unsigned gBootFlipCalls = 0;
static unsigned gLastValReason = 99;
static bool gLastValAccepted = false;
static unsigned gStandbyNotifyOff = 0, gStandbyNotifyOn = 0;
static unsigned gStandbyWaitAwakeCalls = 0;
static unsigned gStandbyOrderSeq = 0, gWaitAwakeSeq = 0, gBlankFalseSeq = 0, gFrameCounterSeq = 0;
static unsigned gVblankArmTrue = 0, gVblankArmFalse = 0;
static bool gVblankHwArmed = false;
static uint64_t gHwVblankLastAbs = 0;
static unsigned gVsyncNotifyCalls = 0, gVsyncObservedLast = 99;

static struct BackendMock {
    unsigned presentCalls = 0;
    unsigned canScanoutCalls = 0;
    unsigned lastLayerCount = 0;
    uint32_t lastBg = 0;
    uint32_t lastActiveMask = 0;
    bool lastFastFlip = false;
    unsigned reserveCalls = 0;
    uint32_t lastReserveCount = 0;
    unsigned blankCalls = 0;
    bool lastBlank = false;
    uint32_t fc = 100;
    uint32_t ctlFlushReg = 0;
    uint32_t pendingFlushMask = 0;
    unsigned pollLatchedCalls = 0;
    unsigned pollLatchedTrueCalls = 0;
    unsigned scanoutReleasedCalls = 0;
    uint64_t armedKeys[native_dpu::kMaxLayers] = {};
    uint64_t shownKeys[native_dpu::kMaxLayers] = {};
    bool ubwcReady = true;
    uint64_t ubwcAnchor = 0;
    IOMemoryDescriptor *ubwcComp = nullptr;
    uint32_t ubwcTotal = 0, ubwcOff = 0, ubwcPitch = 0, ubwcFlag = 0;
    bool ubwcForceRetainFail = false;
    bool ubwcMatchOverride = true;
} gB;

static bool native_dpu_ubwc_ready(void) { return gB.ubwcReady; }
static bool native_dpu_retain_ubwc_companion(uint64_t anchor_pa, IOMemoryDescriptor **out_comp,
    uint32_t *out_total, uint32_t *out_off, uint32_t *out_pitch, uint32_t *out_flag) {
    if (out_comp) *out_comp = nullptr;
    if (!gB.ubwcAnchor || anchor_pa != gB.ubwcAnchor || gB.ubwcForceRetainFail) return false;
    if (gB.ubwcComp) { gB.ubwcComp->retain(); gB.ubwcComp->prepare(); }
    if (out_comp) *out_comp = gB.ubwcComp;
    if (out_total) *out_total = gB.ubwcTotal;
    if (out_off) *out_off = gB.ubwcOff;
    if (out_pitch) *out_pitch = gB.ubwcPitch;
    if (out_flag) *out_flag = gB.ubwcFlag;
    return true;
}
static bool native_dpu_query_ubwc_surface(uint64_t anchor_pa, uint32_t *out_total,
    uint32_t *out_off, uint32_t *out_pitch, uint32_t *out_flag) {
    if (!gB.ubwcAnchor || anchor_pa != gB.ubwcAnchor) return false;
    if (out_total) *out_total = gB.ubwcTotal;
    if (out_off) *out_off = gB.ubwcOff;
    if (out_pitch) *out_pitch = gB.ubwcPitch;
    if (out_flag) *out_flag = gB.ubwcFlag;
    return true;
}
static bool native_dpu_ubwc_companion_matches(uint64_t, const IOMemoryDescriptor *, bool) {
    return gB.ubwcMatchOverride;
}
static void native_dpu_set_scanout_slot(unsigned, uint64_t) {}
static uint32_t native_ufs_dpu_map(unsigned slot, const uint64_t *, unsigned count) {
    assert(slot < 12u); // WB slot 12 MUST NEVER be mapped!
    assert(count > 0u);
    gMappedSlotMask |= (1u << slot);
    return 0x10000000U + slot * 0x04000000U;
}
static void sheng_dpu_vblank_arm(bool on) {
    gVblankHwArmed = on;
    if (on) ++gVblankArmTrue; else ++gVblankArmFalse;
}
static uint64_t sheng_dpu_vblank_last_abs(void) { return gHwVblankLastAbs; }
static void sheng_display_standby_notify(bool off) {
    if (off) ++gStandbyNotifyOff; else ++gStandbyNotifyOn;
}
static void sheng_display_standby_wait_awake(void) {
    ++gStandbyWaitAwakeCalls;
    gWaitAwakeSeq = ++gStandbyOrderSeq;
}
static void native_adreno_disarm_display_watch(void) {}
static void native_legacy_vsync_notify(void *, uint64_t, uint64_t, uint64_t) { ++gVsyncNotifyCalls; }
static void native_legacy_vsync_observed(unsigned ev, unsigned) { gVsyncObservedLast = ev; }
static int PE_current_console(PE_Video *v) { *v = gVideo; return 0; }
static bool PE_parse_boot_argn(const char *, void *out, int len) {
    assert(len == 4);
    unsigned v = 1;
    std::memcpy(out, &v, 4);
    return true;
}
static uint64_t gNowUs = 1000;
static uint64_t mach_absolute_time() { return gNowUs * 24ULL; }
#if !defined(NATIVE_LEGACY_MACOS) || !NATIVE_LEGACY_MACOS
static uint64_t mach_continuous_time() { return gNowUs * 24ULL; }
#endif
static void absolutetime_to_nanoseconds(uint64_t abs, uint64_t *outNs) { *outNs = (abs * 1000ULL) / 24ULL; }
static void nanoseconds_to_absolutetime(uint64_t ns, uint64_t *outAbs) { *outAbs = (ns * 24ULL) / 1000ULL; }
static bool native_legacy_prepare_scanout() { return true; }
static void native_legacy_swap_stage(unsigned) {}
static void native_legacy_frame_observed(unsigned, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t) {}
static void native_legacy_swap_validation_observed(bool accepted, unsigned reason, const void *, const void *) {
    gLastValAccepted = accepted;
    gLastValReason = reason;
}
static void native_legacy_surface_rejected(uint64_t, uint64_t, uint32_t, uint32_t, uint64_t, uint64_t, uint64_t) {}
static void native_legacy_transfer_observed(IOReturn, const void *, uint64_t) {}
static void noteSurface(OSObject *, IOMemoryDescriptor *) {}
static void countFormat(unsigned i) { ++native_legacy_formats[i]; }

static bool mockCanScanout(void *, const native_dpu::LayerDesc *, uint32_t) {
    ++gB.canScanoutCalls;
    return true;
}
static bool mockPresentBg(void *, const native_dpu::LayerDesc *layers, uint32_t count,
                          uint32_t bg, bool fastFlip, uint64_t *) {
    ++gB.presentCalls;
    gB.lastLayerCount = count;
    gB.lastBg = bg;
    gB.lastFastFlip = fastFlip;
    gB.lastActiveMask = 0;
    for (unsigned i = 0; i < native_dpu::kMaxLayers; ++i) gB.armedKeys[i] = 0;
    unsigned armed = 0;
    for (uint32_t i = 0; i < count && i < native_dpu::kMaxLayers; ++i) {
        if (layers[i].active) {
            gB.lastActiveMask |= (1u << i);
            gB.armedKeys[armed++] = layers[i].surface.first ? layers[i].surface.first : uint64_t(layers[i].iova);
        }
    }
    // Full reprogram asserts CTL_FLUSH_MASK_CTL (1<<17) | LM0 (1<<6) | active pipes; fast flip asserts pipe bits only.
    const uint32_t flushMask = fastFlip ? (gB.lastActiveMask ? gB.lastActiveMask : 1u)
                                        : ((1u << 17) | (1u << 6) | gB.lastActiveMask);
    gB.pendingFlushMask = flushMask;
    gB.ctlFlushReg = flushMask;
    return true;
}
static bool mockPollLatched(void *, uint64_t *outConfirmAbs) {
    ++gB.pollLatchedCalls;
    if ((gB.ctlFlushReg & gB.pendingFlushMask) != 0u) return false;
    ++gB.pollLatchedTrueCalls;
    gB.pendingFlushMask = 0u;
    // Mirrors QcomDpu9FuxiScanout fuxiDpu9PollLatched: promotes armedKeys -> shownKeys and zeroes armedKeys!
    // Calling pollLatched() a second time before a new present() would wipe shownKeys to 0!
    for (unsigned i = 0; i < native_dpu::kMaxLayers; ++i) {
        gB.shownKeys[i] = gB.armedKeys[i];
        gB.armedKeys[i] = 0u;
    }
    if (outConfirmAbs) *outConfirmAbs = mach_absolute_time();
    return true;
}
static void mockScanoutReleased(void *) { ++gB.scanoutReleasedCalls; }
static uint32_t mockFrameCounter(void *) {
    gFrameCounterSeq = ++gStandbyOrderSeq;
    return gB.fc;
}
static void mockReserveScanout(void *, const native_dpu::SurfaceKey *, uint32_t count) {
    ++gB.reserveCalls;
    gB.lastReserveCount = count;
}
static bool mockBlank(void *, bool on) {
    ++gB.blankCalls;
    gB.lastBlank = on;
    if (!on) gBlankFalseSeq = ++gStandbyOrderSeq;
    if (on) {
        gB.pendingFlushMask = (1u << 17) | (1u << 6);
        gB.ctlFlushReg = gB.pendingFlushMask;
        for (unsigned i = 0; i < native_dpu::kMaxLayers; ++i) {
            gB.armedKeys[i] = 0;
            gB.shownKeys[i] = 0;
        }
    }
    return true;
}

struct Timer {
    unsigned cancels = 0;
    uint64_t lastWake = 0;
    void cancelTimeout() { ++cancels; }
    void wakeAtTime(uint64_t t) { lastWake = t; }
};

struct Display {
    static constexpr uint32_t kBootIova = 0xb8000000U, kBootStride = 0x2fa0U, kCtlFlush = 0x15018U;
    uint32_t dispW = 1206, dispH = 2622;
    IOMemoryMap *bootMapping = nullptr;
    volatile uint32_t *mdp = nullptr;
    bool primary = true, logicalPM = true, transferred = false, gpuBypass = false, shadowValid = false;
    bool directOn = true, directBoot = false, backendActive = true, hasBackendLayout = false, gopHwVblank = false, phase1 = false, latchCoarseWake = false;
    bool gopVsyncPll = false, timedKickDeferred = false, stagedReady = false, hasPrevConfirmedHash = false;
    bool vsyncArmed = false, mockVsyncWanted = false, fenceWatchArmed = false, fenceCaptured = false, fenceSlow = false;
    int shownSlot = -1, pendingSlot = -1, stagedSlot = -1;
    uint32_t shownStride = 0, pendingObs5FrameId = 0, pendingFenceWaitUs = 0, obsContentGen = 0, hwVblankWatchdogMisses = 0;
    uint32_t fenceTarget = 0, fenceTarget1 = 0;
    uint8_t pendingDigestFlags = 0;
    unsigned vsyncHz = 120u;
    uint64_t directClock = 0, traceNextRequest = 0, latchStart = 0, vsyncPllAnchor = 0, lastConfirmedLatchUs = 0;
    uint64_t vsyncInterval = 200000ULL, vsyncNext = 0, vsyncPllMaxSlew = 12000ULL, measuredPeriod = 0, lastConfirmedLatchAbs = 0;
    uint64_t latchCoarseOvershoots = 0, obsValidatedUs = 0, pendingFlipSubmitUs = 0, pendingContentHash = 0, prevConfirmedHash = 0, fenceSince = 0;
    native_timed_present::PeriodEstimator periodEst = {};
    // Mock IOMFB pending queue (supports both TAILQ_INSERT_TAIL and macOS TAILQ_INSERT_HEAD priority preemption!)
    std::vector<const OriginalLegacySwapRequest *> mockQueue;
    const OriginalLegacySwapRequest *mockCurrent = nullptr;
    bool forceRetireFail = false;
    const OriginalLegacySwapRequest *pendingReq = nullptr;
    const OriginalLegacySwapRequest *latchRequest = nullptr;
    const OriginalLegacySwapRequest *fenceFor = nullptr;
    const OriginalLegacySwapRequest *gpuRequest = nullptr;
    const OriginalLegacySwapRequest *stagedRequest = nullptr;
    Timer latchTimerObj, vsyncTimerObj, fenceTimerObj;
    Timer *latchTimer = &latchTimerObj;
    Timer *vsyncTimer = &vsyncTimerObj;
    Timer *fenceTimer = &fenceTimerObj;
    native_dpu::FetchLayout lastBackendLayout = {};
    native_display::ScanReturn scanReturn;
    native_display::SnapshotPin snapshotPin;
    static inline const char scanBlank = 0;
    struct E1Snapshot {
        bool valid = false;
        uint32_t globalTarget = 0, surfTarget[2] = {};
        uint64_t startUs = 0, surfReadyUs = 0, globalReadyUs = 0;
        uint16_t flags = 0;
        uint32_t fenceWaitUs = 0;
    } pendingE1;
    struct DirectSlot {
        OSObject *surface;
        IOMemoryDescriptor *memory;
        IOMemoryDescriptor *compMemory;
        uint32_t iova;
        uint32_t pages;
        uint64_t used;
        uint64_t physical;
        uint64_t midPhysical;
        uint64_t lastPhysical;
        uint64_t anchorPhysical;
        native_dpu::UbwcInfo ubwc;
    };
    static constexpr unsigned kDirectSlots = 4;
    DirectSlot directSlots[kDirectSlots] = {};
    std::vector<uint64_t> directPagesBuf = std::vector<uint64_t>(16384, 0);
    uint64_t *directPages = directPagesBuf.data();
    void handOffConsole() {}
    unsigned finishCalls = 0, armLatchCalls = 0, retireCalls = 0, kickCalls = 0;
    bool gpuLayersReady = true;

    void getDisplayDimensions(uint32_t *w, uint32_t *h) const { *w = dispW; *h = dispH; }
    static uint32_t halfOfferFormat() { return NGP_RGBA16F_LINEAR; }
    uint64_t nowUs() const { return gNowUs; }
    const OriginalLegacySwapRequest *pendingSwapRequest() const {
        return !mockQueue.empty() ? mockQueue.front() : pendingReq;
    }
    mutable unsigned queuedAfterCalls = 0;
    const OriginalLegacySwapRequest *queuedAfter(const OriginalLegacySwapRequest *r) const {
        ++queuedAfterCalls;
        if (!r || mockQueue.empty()) return nullptr;
        for (size_t i = 0; i + 1 < mockQueue.size(); ++i) {
            if (mockQueue[i] == r) return mockQueue[i + 1];
        }
        return nullptr;
    }
    bool activateOnlyPendingSwap(const OriginalLegacySwapRequest *r) {
        if (!r || mockCurrent) return false;
        if (!mockQueue.empty()) {
            if (mockQueue.front() != r) return false;
            mockQueue.erase(mockQueue.begin());
            mockCurrent = r;
            return true;
        }
        if (pendingReq == r) {
            pendingReq = nullptr;
            mockCurrent = r;
            return true;
        }
        return false;
    }
    bool vsyncWanted() const { return mockVsyncWanted; }
    void disarmFenceWatch() { fenceWatchArmed = false; }
    void advanceStagedFence() {}
    uint64_t traceId(const OriginalLegacySwapRequest *) const { return 1; }
    uint64_t seqOf(const OriginalLegacySwapRequest *) const { return 0; }
    void confirmObservedLatch(uint64_t) {}
    void flipStagedNow() {}
    void kickSwapQueue() { ++kickCalls; }
    bool retireSwap(const OriginalLegacySwapRequest *r, bool, uint64_t) {
        if (forceRetireFail) return false;
        if (ml && ml->activeRequest == r) {
            if (mockCurrent != r) { ml->activeRequest = nullptr; return false; }
            ml->activeRequest = nullptr;
            mockCurrent = nullptr;
        } else if (!mockQueue.empty()) {
            if (!activateOnlyPendingSwap(r)) return false;
            mockCurrent = nullptr;
        }
        ++retireCalls;
        removeValidated(r);
        return true;
    }
    void stat(unsigned i) { ++native_legacy_swapstat[i]; }
    void note(unsigned, int, const OriginalLegacySwapRequest *r) {
        if (r) {
            /* Mirror real note() gpu-trace dereference so ASan catches any UAF on freed latchRequest! */
            OSObject *s = nullptr;
            std::memcpy(&s, r->raw + kRequestSurfaces, sizeof(s));
            (void)s;
        }
    }
    void noteFlipDelay(const OriginalLegacySwapRequest *) {}
    void noteScanTaken(const OriginalLegacySwapRequest *, const void *) {}
    void removeValidated(const OriginalLegacySwapRequest *r) { if (ml) mlRemoveValidated(r); }
    unsigned validatedCount() const { return ml ? mlValidatedCount() : 0; }
    void armLatchTimer(bool) { ++armLatchCalls; }
    void finishTransfer(const OriginalLegacySwapRequest *r, bool, uint64_t) {
        ++finishCalls;
        removeValidated(r);
        transferred = false;
    }
    void flip(uint32_t iova, uint32_t stride, const DirectSlot * = nullptr) {
        ++gBootFlipCalls;
        gLastBootFlipIova = iova;
        gLastBootFlipStride = stride;
    }
    bool gpuWroteLayers(const OriginalLegacySwapRequest *, const int *, unsigned, E1Snapshot *) {
        return gpuLayersReady;
    }
#include "methods.inc"
};

static OriginalLegacySwapRequest makeMlReq(OSObject *s[4], const uint32_t srect[4][4],
    const uint32_t drect[4][4], uint32_t upd, uint32_t comp, uint32_t bg,
    uint32_t dw = 1206, uint32_t dh = 2622) {
    OriginalLegacySwapRequest r = {};
    std::memcpy(r.raw + kRequestSurfaces, s, sizeof(OSObject *) * 4);
    for (unsigned l = 0; l < 4; ++l) {
        std::memcpy(r.raw + kRequestRect0 + l * 16, srect[l], 16);
        std::memcpy(r.raw + kRequestRect1 + l * 16, drect[l], 16);
    }
    uint32_t masks[3] = {upd, comp, bg};
    std::memcpy(r.raw + kRequestMasks, masks, 12);
    uint32_t dims[2] = {dw, dh};
    std::memcpy(r.raw + kRequestDims, dims, 8);
    return r;
}

int main() {
    static NativeDpuBackendOps v2Ops{};
    v2Ops.abiVersion = native_dpu::kBackendAbiVersionV2;
    v2Ops.structSize = sizeof(NativeDpuBackendOps);
    v2Ops.capabilities = native_dpu::kCapMultiLayer | native_dpu::kCapDefaultMultiLayer |
                         native_dpu::kCapUbwcCompanion | native_dpu::kCapFastFlip;
    v2Ops.name = "mock-fuxi-v2";
    v2Ops.canScanout = mockCanScanout;
    v2Ops.presentWithBackground = mockPresentBg;
    v2Ops.pollLatched = mockPollLatched;
    v2Ops.scanoutReleased = mockScanoutReleased;
    v2Ops.frameCounter = mockFrameCounter;
    v2Ops.reserveScanout = mockReserveScanout;
    v2Ops.blank = mockBlank;
    v2Ops.internalSlotMask = 0x0fffU;
    v2Ops.defaultMaxLayers = 4U;
    gDpuBackendOps = &v2Ops;

    std::vector<unsigned char> bootFb((1206 * 4 + 64) * 2622, 0);
    IOMemoryMap bootMap{bootFb.data(), 0xd4000000ULL, bootFb.size()};
    gVideo = PE_Video{0xd4000000ULL, 1206 * 4 + 64, 1206, 2622, 32, 1, 0};

    Display d;
    d.bootMapping = &bootMap;
    d.directPagesCap = 16384u;

    /* 1. directToBoot uses actual bootMapping PA and video.v_rowBytes (NOT hardcoded sheng 0xb8000000/0x2fa0)! */
    d.directToBoot();
    assert(gLastBootFlipIova == 0xd4000000U);
    assert(gLastBootFlipStride == 1206U * 4U + 64U);

    /* Initialize MultiLayerState with DP-safe mask 0x0f0fU first to test slot isolation. */
    IOSimpleLock lock{};
    Display::MultiLayerState state{};
    state.maxLayers = 4;
    state.slotMask = native_dpu::kDefaultSlotMaskMultiDpSafe; // 0x0f0fU: slots 4..7 & 12 FORBIDDEN!
    state.ubwcEnabled = true;
    state.planLock = &lock;
    for (unsigned l = 0; l < 4; ++l) {
        state.shownSlots[l] = state.pendingSlots[l] = state.stagedSlots[l] = -1;
    }
    d.ml = &state;

    /* 2. Allocate 8 surfaces -> MUST only use {0..3, 8..11}, NEVER {4..7} or 12! */
    std::vector<IOMemoryDescriptor *> mems;
    std::vector<FakeSurface *> surfs;
    gMappedSlotMask = 0;
    for (unsigned i = 0; i < 8; ++i) {
        auto *m = new IOMemoryDescriptor(0x90000000ULL + i * 0x100000ULL, 64 * 4096);
        auto *s = new FakeSurface(m, 256, 256, 1024, 256 * 1024, 0x42475241U, 0);
        mems.push_back(m);
        surfs.push_back(s);
        int sl = d.directSlot(s, m, 256, 256, false);
        assert(sl >= 0 && sl < 12);
        assert(sl < 4 || sl >= 8); // slots 4..7 NEVER allocated!
        if (i < 4) state.shownSlots[i] = sl;      // pin first 4 allocated slots as live shownSlots[0..3]
        else state.pendingSlots[i - 4] = sl;      // pin remaining 4 allocated slots as pendingSlots[0..3]
    }
    assert((gMappedSlotMask & 0x10f0U) == 0U);
    assert(gMappedSlotMask == 0x0f0fU);

    /* 3. Pinning test: evicting with 4 shownSlots + 4 pendingSlots pinned MUST fail (-1), never evicting a live slot! */
    IOMemoryDescriptor extraMem(0xa0000000ULL, 64 * 4096);
    FakeSurface extraSurf(&extraMem, 256, 256, 1024, 256 * 1024, 0x42475241U, 0);
    assert(d.directSlot(&extraSurf, &extraMem, 256, 256, false) == -1);
    for (unsigned l = 0; l < 4; ++l) state.pendingSlots[l] = -1;

    /* 4. Non-DP mask 0x0fffU (fuxi) allows all 12 slots 0..11, still NEVER slot 12! */
    state.slotMask = 0x0fffU;
    int slExtra = d.directSlot(&extraSurf, &extraMem, 256, 256, false);
    assert(slExtra >= 4 && slExtra <= 7);

    /* 5. Multi-layer validate + kick with 4 active layers, completed=0x1 (NOT disabled!), arbitrary ARGB bg,
          plus scaled layer triggering reserveScanout BEFORE gpuWroteLayers! */
    const uint32_t fullS[4] = {0, 0, 1206, 2622};
    const uint32_t subS[4]  = {0, 0, 256, 256};
    const uint32_t d0[4] = {0, 0, 1206, 2622};
    const uint32_t d1[4] = {10, 20, 256, 256};
    const uint32_t d2[4] = {300, 400, 512, 512}; // scaled 2x -> triggers reserveScanout!
    const uint32_t d3[4] = {800, 100, 256, 256};
    IOMemoryDescriptor mFull(0xb0000000ULL, 1206ULL * 4 * 2622 + 4096);
    FakeSurface sFull(&mFull, 1206, 2622, 1206 * 4, 1206ULL * 4 * 2622, 0x42475241U, 0);
    OSObject *lSurfs[4] = {&sFull, surfs[1], surfs[2], surfs[3]};
    uint32_t sRects[4][4], dRects[4][4];
    std::memcpy(sRects[0], fullS, 16); std::memcpy(dRects[0], d0, 16);
    std::memcpy(sRects[1], subS, 16);  std::memcpy(dRects[1], d1, 16);
    std::memcpy(sRects[2], subS, 16);  std::memcpy(dRects[2], d2, 16);
    std::memcpy(sRects[3], subS, 16);  std::memcpy(dRects[3], d3, 16);

    /* Note: completed=0x80000001 has bit 0 set, but surfaces[0]!=nullptr -> MUST stay active! */
    auto req4 = makeMlReq(lSurfs, sRects, dRects, 0x8000000fU, 0x80000001U, 0xff112233U);
    assert(d.validateSwapMultiLayer(&req4));
    gB.presentCalls = 0; gB.reserveCalls = 0; d.armLatchCalls = 0;
    assert(d.kickOnceMultiLayer(&req4));
    assert(gB.presentCalls == 1);
    assert(gB.lastActiveMask == 0x0fU);
    assert(gB.lastBg == 0xff112233U);
    assert(gB.reserveCalls == 2); // 1x reserve(prepCount=1) before fence + 1x release(0) after flip!
    assert(d.latchRequest == &req4 && d.armLatchCalls == 1);
    assert(state.pendingHasCounter && state.pendingStartCounter == 100);

    /* Simulate real latchTick() with CMD-mode frameCounter + CTL_FLUSH ordering (no double-pollLatched wipe!). */
    const unsigned pollBefore = gB.pollLatchedCalls;
    /* Case A: CTL_FLUSH cleared to 0 early while frameCounter has NOT advanced -> pollLatched MUST NOT run! */
    gB.ctlFlushReg = 0u;
    gNowUs += 1000;
    d.latchTick();
    assert(gB.pollLatchedCalls == pollBefore);
    assert(d.latchRequest == &req4);
    assert(gB.armedKeys[0] != 0u);
    /* Case B: frameCounter advances, but CTL_FLUSH is still pending -> pollLatched returns false, armedKeys intact! */
    gB.fc = 101;
    gB.ctlFlushReg = gB.pendingFlushMask;
    gNowUs += 1000;
    d.latchTick();
    assert(gB.pollLatchedCalls == pollBefore + 1);
    assert(gB.pollLatchedTrueCalls == 0);
    assert(d.latchRequest == &req4);
    assert(gB.armedKeys[0] != 0u);
    /* Case C: CTL_FLUSH clears -> pollLatched returns true ONCE, promotes armedKeys -> shownKeys (NON-ZERO!), retires req4! */
    gB.ctlFlushReg = 0u;
    gNowUs += 1000;
    d.latchTick();
    assert(gB.pollLatchedTrueCalls == 1);
    assert(gB.shownKeys[0] == 0xb0000000ULL);
    assert(d.latchRequest == nullptr && !d.transferred);
    assert(d.shownSlot == state.shownSlots[0]);

    /* 6. Disable layers 2..3 (surfaces[2]=surfaces[3]=nullptr) and verify cursor/layer-1-only update
          MUST still wait for hardware CTL_FLUSH latch before retiring (no mid-frame CTL_0/pendingFlushMask race)! */
    OSObject *only01[4] = {nullptr, surfs[1], nullptr, nullptr};
    auto reqDrop23 = makeMlReq(only01, sRects, dRects, 0x0000000cU, 0x0000000cU, 0);
    assert(d.validateSwapMultiLayer(&reqDrop23));
    assert(d.kickOnceMultiLayer(&reqDrop23));
    assert(!gB.lastFastFlip);
    assert(gB.lastActiveMask == 0x03U);
    assert(d.latchRequest == &reqDrop23);
    gB.fc = 102; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    assert(d.latchRequest == nullptr && !d.transferred);

    /* Move cursor/overlay (layer 1 only updated, same slot, layers 2..3 inactive):
       MUST arm latchRequest, MUST NOT call finishTransfer early, and MUST hold off any next swap until latch! */
    dRects[1][0] = 50; dRects[1][1] = 60;
    auto reqCursor = makeMlReq(only01, sRects, dRects, 0x00000002U, 0x00000000U, 0);
    assert(d.validateSwapMultiLayer(&reqCursor));
    const unsigned finBefore = d.finishCalls;
    const unsigned armBefore = d.armLatchCalls;
    const unsigned presBefore = gB.presentCalls;
    assert(d.kickOnceMultiLayer(&reqCursor));
    assert(d.latchRequest == &reqCursor);
    assert(d.transferred);
    assert(d.finishCalls == finBefore);
    assert(d.armLatchCalls == armBefore + 1);
    assert(gB.presentCalls == presBefore + 1);
    assert(!gB.lastFastFlip); // layer 1 geometry moved -> full reprogram with CTL_FLUSH_MASK_CTL!
    assert(state.pendingHasCounter && state.pendingStartCounter == 102);
    assert(state.nextLayerState[1].geom.dx == 50 && state.nextLayerState[1].geom.dy == 60);
    assert(state.curLayerState[1].geom.dx == 10 && state.curLayerState[1].geom.dy == 20); // not yet latched!

    /* A subsequent rotation swap arriving while cursor CTL_FLUSH is still pending MUST be held off (no CTL_0 overwrite!). */
    const uint32_t heldBefore = native_legacy_swapstat[5];
    auto reqRotDuringCursor = makeMlReq(lSurfs, sRects, dRects, 0x00000004U, 0x00000000U, 0);
    assert(d.validateSwapMultiLayer(&reqRotDuringCursor));
    assert(d.kickOnceMultiLayer(&reqRotDuringCursor));
    assert(native_legacy_swapstat[5] == heldBefore + 1);
    assert(gB.presentCalls == presBefore + 1); // MUST NOT overwrite CTL_0 / pendingFlushMask mid-frame!
    assert(d.latchRequest == &reqCursor);

    /* Complete cursor latch -> promotes curLayerState[1] and retires cleanly. */
    gB.fc = 103; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    assert(d.latchRequest == nullptr && !d.transferred);
    assert(state.curLayerState[1].geom.dx == 50 && state.curLayerState[1].geom.dy == 60);

    /* 6b. Rotation layer-count & geometry transition: 2 layers -> 3 layers -> 2 layers -> 3 layers + fast-flip ping-pong! */
    /* Kick reqRotDuringCursor (re-enables layer 2: 2 -> 3 layers) -> MUST NOT fastFlip! */
    assert(d.kickOnceMultiLayer(&reqRotDuringCursor));
    assert(!gB.lastFastFlip && gB.lastActiveMask == 0x07U);
    gB.fc = 104; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    assert(d.latchRequest == nullptr);

    /* Background-only update (updated=0x80000000, layer 0 unchanged) MUST also wait for latch! */
    OSObject *noSurfs[4] = {nullptr, nullptr, nullptr, nullptr};
    auto reqBgOnly = makeMlReq(noSurfs, sRects, dRects, 0x80000000U, 0x80000000U, 0xff445566U);
    assert(d.validateSwapMultiLayer(&reqBgOnly));
    assert(d.kickOnceMultiLayer(&reqBgOnly));
    assert(d.latchRequest == &reqBgOnly && !gB.lastFastFlip && gB.lastBg == 0xff445566U);
    gB.fc = 105; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    assert(d.latchRequest == nullptr && state.curBackground == 0xff445566U);

    /* Abandoned speculative swap changing background to white MUST NOT leak into next partial swap without bit 31! */
    auto reqSpecBg = makeMlReq(noSurfs, sRects, dRects, 0x80000000U, 0x80000000U, 0xffffffffU);
    assert(d.validateSwapMultiLayer(&reqSpecBg));
    /* Never kick reqSpecBg; validate & kick a partial layer-1 swap without bit 31 instead. */
    dRects[1][0] = 64;
    auto reqPartialAfterSpec = makeMlReq(only01, sRects, dRects, 0x00000002U, 0x00000000U, 0);
    assert(d.validateSwapMultiLayer(&reqPartialAfterSpec));
    assert(d.kickOnceMultiLayer(&reqPartialAfterSpec));
    assert(gB.lastBg == 0xff445566U); // inherited curBackground, NOT abandoned white 0xffffffff!
    gB.fc = 106; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    d.removeValidated(&reqSpecBg);

    /* Same 3-layer layout with only layer-0 buffer swapped -> MUST fastFlip! */
    IOMemoryDescriptor mFullB(0xb4000000ULL, 1206ULL * 4 * 2622 + 4096);
    FakeSurface sFullB(&mFullB, 1206, 2622, 1206 * 4, 1206ULL * 4 * 2622, 0x42475241U, 0);
    OSObject *swap0Only[4] = {&sFullB, nullptr, nullptr, nullptr};
    auto reqPingPong = makeMlReq(swap0Only, sRects, dRects, 0x00000001U, 0x00000000U, 0);
    assert(d.validateSwapMultiLayer(&reqPingPong));
    assert(d.kickOnceMultiLayer(&reqPingPong));
    assert(gB.lastFastFlip && gB.lastActiveMask == 0x07U);
    gB.fc = 107; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    assert(gB.shownKeys[0] == 0xb4000000ULL);

    /* 6c. Black blank swap: fills bootMapping with black and calls ops->blank(true) ONCE without a spurious boot flip! */
    std::memset(bootFb.data(), 0xaa, bootFb.size());
    const unsigned bootFlipsBeforeBlank = gBootFlipCalls;
    const unsigned blankBefore = gB.blankCalls;
    auto reqBlackBlank = makeMlReq(noSurfs, sRects, dRects, 0x8000000fU, 0x8000000fU, 0xff000000U);
    assert(d.validateSwapMultiLayer(&reqBlackBlank));
    assert(gLastValAccepted && gLastValReason == 5u && gPanelBlanked && native_legacy_panel_off == 1u);
    assert(d.kickOnceMultiLayer(&reqBlackBlank));
    assert(gBootFlipCalls == bootFlipsBeforeBlank); // NO redundant directToBoot flip racing ops->blank(true)!
    assert(gB.blankCalls == blankBefore + 1 && gB.lastBlank);
    assert(d.directBoot && !d.hasBackendLayout);
    uint32_t blankPx = 0;
    std::memcpy(&blankPx, bootFb.data(), 4);
    assert(blankPx == 0xff000000U);

    /* Wake from blank into a 0-layer non-black solid-color backdrop:
       - MUST report reason==0 (NOT reason==5!), keeping backlight on, clearing gPanelBlanked & native_legacy_panel_off,
         and notifying standby awake!
       - MUST call sheng_display_standby_wait_awake() BEFORE ops->blank(false) and ops->frameCounter()! */
    const unsigned standbyWakeBefore = gStandbyNotifyOn;
    gStandbyOrderSeq = gWaitAwakeSeq = gBlankFalseSeq = gFrameCounterSeq = 0;
    auto reqSolidWake = makeMlReq(noSurfs, sRects, dRects, 0x80000000U, 0x80000000U, 0xff223344U);
    assert(d.validateSwapMultiLayer(&reqSolidWake));
    assert(gLastValAccepted && gLastValReason == 0u && !gPanelBlanked && native_legacy_panel_off == 0u);
    assert(gStandbyNotifyOn == standbyWakeBefore + 1);
    assert(d.kickOnceMultiLayer(&reqSolidWake));
    assert(gWaitAwakeSeq > 0 && gWaitAwakeSeq < gBlankFalseSeq && gBlankFalseSeq < gFrameCounterSeq);
    assert(gB.blankCalls == blankBefore + 2 && !gB.lastBlank);
    assert(!gB.lastFastFlip && gB.lastBg == 0xff223344U && !d.hasBackendLayout);
    assert(d.latchRequest == &reqSolidWake && state.pendingHasCounter && state.pendingStartCounter == 107);
    gB.fc = 108; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    assert(d.latchRequest == nullptr && state.curBackground == 0xff223344U);

    /* 7b. macOS transform guard: non-zero transform word at 0x268 + l*4 MUST be rejected when NATIVE_LEGACY_MACOS=1. */
    auto reqTransformed = req4;
    const uint32_t hflip = 5u;
    std::memcpy(reqTransformed.raw + 0x268u + 1u * 4u, &hflip, 4);
#if defined(NATIVE_LEGACY_MACOS) && NATIVE_LEGACY_MACOS
    assert(!d.validateSwapMultiLayer(&reqTransformed));
#else
    assert(d.validateSwapMultiLayer(&reqTransformed));
#endif

    /* 7. UBWC coverage check uses layer source (256x256), NOT display dims (1206x2622),
          and hard-rejects (-2) when companion is registered but fails coverage/retain! */
    IOMemoryDescriptor ubwcSrc(0xc0000000ULL, 256 * 256 * 4);
    IOMemoryDescriptor ubwcComp(0xc1000000ULL, 4096 + 256 * 1024);
    FakeSurface ubwcSurf(&ubwcSrc, 256, 256, 1024, 256 * 1024, 0x42475241U, 0);
    gB.ubwcAnchor = 0xc0000000ULL;
    gB.ubwcComp = &ubwcComp;
    gB.ubwcTotal = 4096 + 256 * 1024;
    gB.ubwcOff = 4096;
    gB.ubwcPitch = 1024; // covers 256 px, would FAIL display width 1206!
    gB.ubwcFlag = 64;    // covers 256x256 (16*64=1024 <= 4096)!
    int slUbwc = d.directSlot(&ubwcSurf, &ubwcSrc, 256, 256, false);
    assert(slUbwc >= 0);
    assert(state.slots[slUbwc].ubwc.active);
    assert(state.slots[slUbwc].anchorPhysical == 0xc0000000ULL);
    assert(state.slots[slUbwc].physical == 0xc1000000ULL);
    assert(ubwcSrc.prepared == 0);  // matches caihong: linear memory completed immediately when companion used!
    assert(ubwcComp.prepared == 1);

    /* 7c. UBWC pixelOffset change on re-layout MUST force directSlot() staleness AND flipLayers() full reprogram! */
    native_dpu::LayerDesc ubwcL[native_dpu::kMaxLayers] = {};
    ubwcL[0].active = true;
    ubwcL[0].format = native_dpu::kFmtBgra8;
    ubwcL[0].stride = gB.ubwcPitch;
    ubwcL[0].iova = state.slots[slUbwc].iova;
    ubwcL[0].geom = {0, 0, 256, 256, 0, 0, 256, 256};
    ubwcL[0].ubwc = state.slots[slUbwc].ubwc;
    assert(d.flipLayers(ubwcL, 1, 0xff000000U));
    assert(!gB.lastFastFlip);
    /* Identical UBWC layout with different IOVA matches fast-flip. */
    ubwcL[0].iova += 0x04000000U;
    assert(d.flipLayers(ubwcL, 1, 0xff000000U));
    assert(gB.lastFastFlip);
    /* Different UBWC pixelOffset (8192 vs 4096) with identical pitch/flagPitch/geom MUST break fast-flip! */
    IOMemoryDescriptor ubwcComp2(0xc1800000ULL, 8192 + 256 * 1024);
    gB.ubwcComp = &ubwcComp2;
    gB.ubwcTotal = 8192 + 256 * 1024;
    gB.ubwcOff = 8192;
    /* directSlot() MUST detect pixelOffset change via native_dpu_query_ubwc_surface even if matchOverride=true! */
    gB.ubwcMatchOverride = true;
    int slUbwc2 = d.directSlot(&ubwcSurf, &ubwcSrc, 256, 256, false);
    assert(slUbwc2 >= 0 && state.slots[slUbwc2].ubwc.pixelOffset == 8192);
    ubwcL[0].iova = state.slots[slUbwc2].iova;
    ubwcL[0].ubwc = state.slots[slUbwc2].ubwc;
    assert(d.flipLayers(ubwcL, 1, 0xff000000U));
    assert(!gB.lastFastFlip); // MUST NOT reuse stale SSPP UBWC fetch layout when pixelOffset changed!

    /* Registered UBWC surface whose retain fails -> hard reject (-2), NEVER silently linear! */
    IOMemoryDescriptor ubwcBad(0xc2000000ULL, 256 * 256 * 4);
    FakeSurface ubwcBadSurf(&ubwcBad, 256, 256, 1024, 256 * 1024, 0x42475241U, 0);
    gB.ubwcAnchor = 0xc2000000ULL;
    gB.ubwcForceRetainFail = true;
    assert(d.directSlot(&ubwcBadSurf, &ubwcBad, 256, 256, false) == -2);

    /* 8. Regression: macOS TAILQ_INSERT_HEAD priority cursor preemption during latchRequest wait!
       On macOS 26C5035r with CursorPlane=1, cursor swaps prepend to the head of IOMFB's pending queue while
       desktopA is awaiting VBlank latch. Submit-time activateOnlyPendingSwap moves desktopA to current_swap,
       so cursorB prepending to head NEVER prevents desktopA from retiring cleanly! */
    auto reqDeskA = makeMlReq(lSurfs, sRects, dRects, 0x80000003U, 0x80000000U, 0xff000000U);
    auto reqCurB = makeMlReq(only01, sRects, dRects, 0x00000002U, 0x00000000U, 0);
    d.mockQueue.clear();
    d.mockCurrent = nullptr;
    assert(d.validateSwapMultiLayer(&reqDeskA));
    d.mockQueue.push_back(&reqDeskA);
    assert(d.kickOnceMultiLayer(&reqDeskA));
    assert(d.latchRequest == &reqDeskA);
    /* Cursor priority swap arrives during latch wait and prepends to HEAD of pending queue! */
    assert(d.validateSwapMultiLayer(&reqCurB));
    d.mockQueue.insert(d.mockQueue.begin(), &reqCurB);
#if defined(NATIVE_LEGACY_MACOS) && NATIVE_LEGACY_MACOS
    /* Submit-time commit moved reqDeskA to mockCurrent; head is reqCurB! */
    assert(state.activeRequest == &reqDeskA && d.mockCurrent == &reqDeskA);
    assert(d.mockQueue.size() == 1 && d.mockQueue.front() == &reqCurB);
    const unsigned retBeforePreempt = d.retireCalls;
    gB.fc = 109; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    /* reqDeskA MUST retire cleanly despite reqCurB at queue head, leaving ZERO zombies! */
    assert(d.retireCalls == retBeforePreempt + 1);
    assert(d.mockCurrent == nullptr && state.activeRequest == nullptr);
    assert(d.mockQueue.size() == 1 && d.mockQueue.front() == &reqCurB);
    /* Now kick & latch reqCurB cleanly too! */
    assert(d.kickOnceMultiLayer(&reqCurB));
    assert(state.activeRequest == &reqCurB && d.mockCurrent == &reqCurB);
    gB.fc = 110; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    assert(d.retireCalls == retBeforePreempt + 2 && d.mockQueue.empty() && d.mockCurrent == nullptr);
#else
    /* Non-macOS path: if retireSwap fails while reqDeskA is still queued behind reqCurB,
       latchTick() MUST NOT erase reqDeskA from validated[] (prevents HoL zombie deadlock!). */
    const unsigned retBeforePreempt = d.retireCalls;
    gB.fc = 109; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    assert(d.retireCalls == retBeforePreempt); // reqCurB was ahead of reqDeskA in non-macOS mode
    assert(d.mlIsValidated(&reqDeskA));        // MUST remain validated while still queued!
    /* Pop reqCurB cleanly, then reqDeskA stays validated and retires! */
    assert(d.kickOnceMultiLayer(&reqCurB));
    gB.fc = 110; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    assert(d.mockQueue.size() == 1 && d.mockQueue.front() == &reqDeskA);
    assert(d.mlIsValidated(&reqDeskA));
    assert(d.kickOnceMultiLayer(&reqDeskA));
    gB.fc = 111; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    assert(d.mockQueue.empty());
#endif

    /* 9. Regression: priority cursor preemption during GPU fence wait (fenceTick) releases reservations & kicks new head! */
    d.gpuLayersReady = false;
    auto reqFenceDesk = makeMlReq(lSurfs, sRects, dRects, 0x00000004U, 0x00000000U, 0); // scaled L2 -> sets reserveScanout
    assert(d.validateSwapMultiLayer(&reqFenceDesk));
    d.mockQueue.push_back(&reqFenceDesk);
    assert(d.kickOnceMultiLayer(&reqFenceDesk));
    assert(d.transferred && state.reservedSlotMask != 0u);
    d.fenceFor = &reqFenceDesk;
    /* Priority cursor prepends ahead of fenceFor! */
    d.mockQueue.insert(d.mockQueue.begin(), &reqCurB);
    const unsigned kicksBeforeFence = d.kickCalls;
    d.fenceTick(true);
    assert(d.fenceFor == nullptr && state.reservedSlotMask == 0u && !d.transferred);
    assert(d.kickCalls == kicksBeforeFence + 1);
    d.gpuLayersReady = true;
    d.mockQueue.clear();
    d.removeValidated(&reqFenceDesk);

    /* 10. Regression: mlAdoptUnvalidatedSwap handles an unvalidated all-NULL L1-disable/empty swap at head! */
    auto reqUnvalDisableL1 = makeMlReq(noSurfs, sRects, dRects, 0x00000002U, 0x00000000U, 0);
    assert(!d.mlIsValidated(&reqUnvalDisableL1));
    assert(d.mlAdoptUnvalidatedSwap(&reqUnvalDisableL1));
    assert(d.mlIsValidated(&reqUnvalDisableL1));
    d.mockQueue.push_back(&reqUnvalDisableL1);
    assert(d.kickOnceMultiLayer(&reqUnvalDisableL1));
    assert(gB.lastActiveMask == 0x01U); // L0 kept active, L1 cleanly disabled!
    gB.fc = 112; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    assert(d.mockQueue.empty());

    /* 11. Regression: latchCanceled (clear_up_swap_queue_gated during in-flight latch) keeps pendingSlots pinned until
           hardware confirms latch, promotes shownSlots, skips retireSwap, AND NEVER dereferences the freed latchRequest!
           Heap-allocate and delete reqCancelLatch before latchTick() so ASan catches any UAF (e.g. SwapInfoA or note()). */
    auto *reqCancelLatch = new OriginalLegacySwapRequest(makeMlReq(lSurfs, sRects, dRects, 0x00000003U, 0x00000000U, 0));
    assert(d.validateSwapMultiLayer(reqCancelLatch));
    d.mockQueue.push_back(reqCancelLatch);
    assert(d.kickOnceMultiLayer(reqCancelLatch));
    assert(d.latchRequest == reqCancelLatch);
    state.latchCanceled = true;
    state.activeRequest = nullptr;
    d.mockQueue.clear();
    d.mockCurrent = nullptr;
    delete reqCancelLatch; // Simulates IOMobileFramebufferLegacy::clear_up_swap_queue_gated() freeing the canceled request!
    const unsigned retBeforeCancel = d.retireCalls;
    const unsigned kickBeforeCancel = d.kickCalls;
    gB.fc = 113; gB.ctlFlushReg = 0u; gNowUs += 1000;
    d.latchTick();
    assert(!state.latchCanceled && d.latchRequest == nullptr && !d.transferred);
    assert(d.retireCalls == retBeforeCancel); // MUST NOT retire already-cancelled swap!
    assert(d.kickCalls == kickBeforeCancel + 1);

    /* 12. Regression: gop-timed-present=1 + !vsyncWanted() MUST flush timedKickDeferred and MUST NOT disarm HW VBlank while deferred! */
    d.gopHwVblank = true;
    d.vsyncArmed = true;
    d.mockVsyncWanted = false;
    d.timedKickDeferred = true;
    d.latchRequest = nullptr;
    gVblankHwArmed = true;
    const unsigned kicksBeforeVb = d.kickCalls;
    d.hwVblankTick();
    assert(!d.timedKickDeferred && !d.vsyncArmed);
    assert(d.kickCalls == kicksBeforeVb + 1); // flushed deferred timed kick!
    assert(!gVblankHwArmed);                  // disarmed only AFTER timedKickDeferred cleared!

    /* Same check for vsyncTick() when vsyncWanted() turned false while timedKickDeferred was set. */
    d.vsyncArmed = true;
    d.mockVsyncWanted = false;
    d.timedKickDeferred = true;
    const unsigned kicksBeforeVs = d.kickCalls;
    d.vsyncTick();
    assert(!d.timedKickDeferred && d.kickCalls == kicksBeforeVs + 1);

    /* Watchdog vsyncTick() recovery when gopHwVblank=true MUST re-arm HW VBlank, and after 2 consecutive misses
       MUST fall back to full vsyncNext cadence instead of degrading permanently to 40 Hz (25 ms)! */
    d.vsyncArmed = true;
    d.mockVsyncWanted = true;
    d.hwVblankWatchdogMisses = 0;
    gVblankHwArmed = false;
    const unsigned armTrueBefore = gVblankArmTrue;
    d.vsyncTick();
    assert(gVblankHwArmed && gVblankArmTrue == armTrueBefore + 1);
    assert(d.hwVblankWatchdogMisses == 1u);
    d.vsyncTick();
    assert(d.hwVblankWatchdogMisses == 2u && d.vsyncTimerObj.lastWake == d.vsyncNext);
    d.hwVblankTick();
    assert(d.hwVblankWatchdogMisses == 0u); // HW VBlank recovery resets watchdog miss counter!

    /* 13. Regression: off-workloop validateSwapMultiLayer() full-table eviction MUST NEVER walk swapQueue via queuedAfter()! */
    std::vector<OriginalLegacySwapRequest> floodReqs(Display::MultiLayerState::kPlanSlots + 2);
    d.mockQueue.clear();
    d.mockQueue.push_back(&reqDeskA);
    d.mockQueue.push_back(&reqCurB);
    d.queuedAfterCalls = 0;
    for (auto &fr : floodReqs) {
        fr = makeMlReq(lSurfs, sRects, dRects, 0x00000001U, 0x00000000U, 0);
        assert(d.validateSwapMultiLayer(&fr));
    }
    assert(d.queuedAfterCalls == 0u); // ZERO off-workloop TAILQ dereferences!
    for (auto &fr : floodReqs) d.removeValidated(&fr);
    d.mockQueue.clear();

    /* 14. Regression: directToBoot() and black blank MUST NOT clobber valLayerState when a newer swap is already validated! */
    auto reqBlackA = makeMlReq(noSurfs, sRects, dRects, 0x8000000fU, 0x8000000fU, 0xff000000U);
    auto reqNextActive = makeMlReq(lSurfs, sRects, dRects, 0x80000003U, 0x80000000U, 0xff000000U);
    assert(d.validateSwapMultiLayer(&reqBlackA));
    assert(d.validateSwapMultiLayer(&reqNextActive));
    assert(state.valLayerState[0].active && state.valLayerState[1].active);
    assert(d.kickOnceMultiLayer(&reqBlackA));
    /* reqNextActive is still validated in ml->plans[], so valLayerState[0..1] MUST remain active! */
    assert(state.valLayerState[0].active && state.valLayerState[1].active);
    d.directBoot = false;
    d.directToBoot();
    assert(state.valLayerState[0].active && state.valLayerState[1].active);
    d.removeValidated(&reqNextActive);

    /* Cleanup allocated mock slots cleanly for LeakSanitizer. */
    for (unsigned k = 0; k < 12; ++k) {
        if (state.slots[k].compMemory) state.slots[k].compMemory->complete();
        else if (state.slots[k].memory) state.slots[k].memory->complete();
    }
    for (auto *s : surfs) delete s;
    for (auto *m : mems) delete m;
    std::puts("PASS: NativeLegacyDisplay multi-layer frontend (4-layer validate/kick, macOS TAILQ_INSERT_HEAD cursor preemption, fenceTick preemption, unvalidated head adoption, latchCanceled SMMU safety, timedKickDeferred vblank flush, reason=0 non-black wake, UBWC staleness, directToBoot)");
    return 0;
}
'''

with tempfile.TemporaryDirectory(prefix='gop-multilayer-') as directory:
    root = Path(directory)
    (root / 'methods.inc').write_text(methods_code)
    (root / 'test.cpp').write_text(harness)
    subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                    '-I', str(repo),
                    str(root / 'test.cpp'), '-o', str(root / 'test')], check=True)
    subprocess.run([str(root / 'test')], check=True)
    # Also verify macOS mode (NATIVE_LEGACY_MACOS=1) transform guard + source invariants for CursorPlane / slot 470/471 / block 65.
    assert 'setProperty("CursorPlane",1ULL,32);' in text, 'FAIL: missing CursorPlane=1 property for macOS multi-layer'
    assert 'removeProperty("CursorPlane");' in text, 'FAIL: missing removeProperty("CursorPlane") in publishOneLayer'
    assert 'setProperty("PreferredTimingElements",timings)' in text, 'FAIL: missing PreferredTimingElements'
    assert 'if(ordinal==0){__atomic_store_n(&native_legacy_panel_off,1u,__ATOMIC_RELEASE);' in text, 'FAIL: setPowerState(0) must not set gPanelBlanked=true'
    assert 'bool are_timings_enabled() const override' in text, 'FAIL: missing macOS slot 470 are_timings_enabled'
    assert 'void clear_up_swap_queue_gated() override' in text, 'FAIL: missing macOS slot 471 clear_up_swap_queue_gated'
    assert 'IOReturn getDigitalModeBlock(' in text, 'FAIL: missing macOS slot 333 getDigitalModeBlock'
    subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-DNATIVE_LEGACY_MACOS=1',
                    '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                    '-I', str(repo),
                    str(root / 'test.cpp'), '-o', str(root / 'test-macos')], check=True)
    subprocess.run([str(root / 'test-macos')], check=True)
