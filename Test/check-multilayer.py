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
flip_layers_method = extract('    // Multi-layer DPU backend flip:', '    static bool validUbwcCoverage(')
direct_slot_method = extract('    static bool validUbwcCoverage(', '    // Multi-layer GPU fence wait')
direct_to_boot_method = extract('    void directToBoot() {', '    bool vsyncWanted() const {')
kick_ml_method = extract('    // Multi-layer direct scanout execution path.', '    void kickOnce() {')
validate_ml_method = extract('    bool validateSwapMultiLayer(', '    bool validateSwap(')

methods_code = '\n'.join([
    ml_types_and_helpers,
    flip_layers_method,
    direct_slot_method,
    direct_to_boot_method,
    kick_ml_method,
    validate_ml_method,
]).replace('__asm__ volatile("dsb sy" ::: "memory");', '')

harness = r'''
#include "NativeLegacyRequest.h"
#include "NativeDpuBackend.h"
#include "NativeGOPWire.h"
#include "NativeSnapshotPin.h"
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
static uint32_t native_legacy_panel_off;
static bool gPanelBlanked = false;
static const NativeDpuBackendOps *gDpuBackendOps = nullptr;
static PE_Video gVideo = {};
static uint32_t gMappedSlotMask = 0;
static uint32_t gLastBootFlipIova = 0, gLastBootFlipStride = 0;

static struct BackendMock {
    unsigned presentCalls = 0;
    unsigned lastLayerCount = 0;
    uint32_t lastBg = 0;
    uint32_t lastActiveMask = 0;
    unsigned reserveCalls = 0;
    uint32_t lastReserveCount = 0;
    unsigned blankCalls = 0;
    bool lastBlank = false;
    uint32_t fc = 100;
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
static bool native_dpu_query_ubwc_surface(uint64_t anchor_pa, uint32_t *, uint32_t *, uint32_t *, uint32_t *) {
    return gB.ubwcAnchor && anchor_pa == gB.ubwcAnchor;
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
static void sheng_dpu_vblank_arm(bool) {}
static void sheng_display_standby_notify(bool) {}
static void sheng_display_standby_wait_awake(void) {}
static int PE_current_console(PE_Video *v) { *v = gVideo; return 0; }
static bool PE_parse_boot_argn(const char *, void *out, int len) {
    assert(len == 4);
    unsigned v = 1;
    std::memcpy(out, &v, 4);
    return true;
}
static uint64_t gNowUs = 1000;
static uint64_t mach_absolute_time() { return gNowUs * 24ULL; }
static bool native_legacy_prepare_scanout() { return true; }
static void native_legacy_swap_stage(unsigned) {}
static void native_legacy_frame_observed(unsigned, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t) {}
static void native_legacy_swap_validation_observed(bool, unsigned, const void *, const void *) {}
static void native_legacy_surface_rejected(uint64_t, uint64_t, uint32_t, uint32_t, uint64_t, uint64_t, uint64_t) {}
static void native_legacy_transfer_observed(IOReturn, const void *, uint64_t) {}
static void noteSurface(OSObject *, IOMemoryDescriptor *) {}
static void countFormat(unsigned i) { ++native_legacy_formats[i]; }

static bool mockPresentBg(void *, const native_dpu::LayerDesc *layers, uint32_t count,
                          uint32_t bg, bool, uint64_t *) {
    ++gB.presentCalls;
    gB.lastLayerCount = count;
    gB.lastBg = bg;
    gB.lastActiveMask = 0;
    for (uint32_t i = 0; i < count && i < native_dpu::kMaxLayers; ++i)
        if (layers[i].active) gB.lastActiveMask |= (1u << i);
    return true;
}
static uint32_t mockFrameCounter(void *) { return gB.fc; }
static void mockReserveScanout(void *, const native_dpu::SurfaceKey *, uint32_t count) {
    ++gB.reserveCalls;
    gB.lastReserveCount = count;
}
static bool mockBlank(void *, bool on) { ++gB.blankCalls; gB.lastBlank = on; return true; }

struct Timer { void cancelTimeout() {} };

struct Display {
    static constexpr uint32_t kBootIova = 0xb8000000U, kBootStride = 0x2fa0U;
    uint32_t dispW = 1206, dispH = 2622;
    IOMemoryMap *bootMapping = nullptr;
    bool primary = true, logicalPM = true, transferred = false, gpuBypass = false, shadowValid = false;
    bool directOn = true, directBoot = false, backendActive = true, hasBackendLayout = false, gopHwVblank = false, phase1 = false, latchCoarseWake = false;
    int shownSlot = -1, pendingSlot = -1, stagedSlot = -1;
    uint32_t shownStride = 0;
    uint64_t directClock = 0, traceNextRequest = 0, latchStart = 0, vsyncPllAnchor = 0, lastConfirmedLatchUs = 0;
    const OriginalLegacySwapRequest *pendingReq = nullptr;
    const OriginalLegacySwapRequest *latchRequest = nullptr;
    const OriginalLegacySwapRequest *fenceFor = nullptr;
    const OriginalLegacySwapRequest *gpuRequest = nullptr;
    const OriginalLegacySwapRequest *stagedRequest = nullptr;
    Timer latchTimerObj;
    Timer *latchTimer = &latchTimerObj;
    native_dpu::FetchLayout lastBackendLayout = {};
    native_display::SnapshotPin snapshotPin;
    static inline const char scanBlank = 0;
    struct E1Snapshot {} pendingE1;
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
    unsigned finishCalls = 0, armLatchCalls = 0;
    bool gpuLayersReady = true;

    void getDisplayDimensions(uint32_t *w, uint32_t *h) const { *w = dispW; *h = dispH; }
    static uint32_t halfOfferFormat() { return NGP_RGBA16F_LINEAR; }
    uint64_t nowUs() const { return gNowUs; }
    const OriginalLegacySwapRequest *pendingSwapRequest() const { return pendingReq; }
    const OriginalLegacySwapRequest *queuedAfter(const OriginalLegacySwapRequest *) const { return nullptr; }
    void stat(unsigned i) { ++native_legacy_swapstat[i]; }
    void note(unsigned, int, const OriginalLegacySwapRequest *) {}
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
    v2Ops.presentWithBackground = mockPresentBg;
    v2Ops.frameCounter = mockFrameCounter;
    v2Ops.reserveScanout = mockReserveScanout;
    v2Ops.blank = mockBlank;
    v2Ops.internalSlotMask = 0x0fffU;
    v2Ops.defaultMaxLayers = 4U;
    gDpuBackendOps = &v2Ops;

    std::vector<unsigned char> bootFb(1206 * 4 * 2622, 0);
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

    /* Simulate latch completion promoting pendingSlots -> shownSlots and disabling layers 2..3 for cursor test. */
    for (unsigned l = 0; l < 4; ++l) {
        state.shownSlots[l] = state.pendingSlots[l];
        state.pendingSlots[l] = -1;
        state.curLayerState[l] = state.nextLayerState[l];
    }
    state.curBackground = state.nextBackground;
    d.shownSlot = state.shownSlots[0];
    d.latchRequest = nullptr;
    d.transferred = false;

    /* 6. Disable layers 2..3 (surfaces[2]=surfaces[3]=nullptr) and verify cursor-only fast update on layer 1! */
    OSObject *only01[4] = {nullptr, surfs[1], nullptr, nullptr};
    auto reqDrop23 = makeMlReq(only01, sRects, dRects, 0x0000000cU, 0x0000000cU, 0);
    assert(d.validateSwapMultiLayer(&reqDrop23));
    assert(d.kickOnceMultiLayer(&reqDrop23));
    assert(gB.lastActiveMask == 0x03U);
    for (unsigned l = 0; l < 4; ++l) {
        state.shownSlots[l] = state.pendingSlots[l];
        state.pendingSlots[l] = -1;
        state.curLayerState[l] = state.nextLayerState[l];
    }
    d.latchRequest = nullptr; d.transferred = false;

    /* Move cursor (layer 1 only updated, same slot, layers 2..3 inactive) -> retires immediately without latchRequest! */
    dRects[1][0] = 50; dRects[1][1] = 60;
    auto reqCursor = makeMlReq(only01, sRects, dRects, 0x00000002U, 0x00000000U, 0);
    assert(d.validateSwapMultiLayer(&reqCursor));
    const unsigned finBefore = d.finishCalls;
    assert(d.kickOnceMultiLayer(&reqCursor));
    assert(d.latchRequest == nullptr); // retired immediately!
    assert(d.finishCalls == finBefore + 1);
    assert(state.curLayerState[1].geom.dx == 50 && state.curLayerState[1].geom.dy == 60);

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

    /* Registered UBWC surface whose retain fails -> hard reject (-2), NEVER silently linear! */
    IOMemoryDescriptor ubwcBad(0xc2000000ULL, 256 * 256 * 4);
    FakeSurface ubwcBadSurf(&ubwcBad, 256, 256, 1024, 256 * 1024, 0x42475241U, 0);
    gB.ubwcAnchor = 0xc2000000ULL;
    gB.ubwcForceRetainFail = true;
    assert(d.directSlot(&ubwcBadSurf, &ubwcBad, 256, 256, false) == -2);

    /* Cleanup allocated mock slots cleanly for LeakSanitizer. */
    for (unsigned k = 0; k < 12; ++k) {
        if (state.slots[k].compMemory) state.slots[k].compMemory->complete();
        else if (state.slots[k].memory) state.slots[k].memory->complete();
    }
    for (auto *s : surfs) delete s;
    for (auto *m : mems) delete m;
    std::puts("PASS: NativeLegacyDisplay multi-layer frontend (4-layer validate/kick, slot mask isolation, UBWC -2 hard reject, reserveScanout, cursor-only fast path, directToBoot)");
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
    assert 'bool are_timings_enabled() const override' in text, 'FAIL: missing macOS slot 470 are_timings_enabled'
    assert 'void clear_up_swap_queue_gated() override' in text, 'FAIL: missing macOS slot 471 clear_up_swap_queue_gated'
    assert 'IOReturn getDigitalModeBlock(' in text, 'FAIL: missing macOS slot 333 getDigitalModeBlock'
    subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-DNATIVE_LEGACY_MACOS=1',
                    '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                    '-I', str(repo),
                    str(root / 'test.cpp'), '-o', str(root / 'test-macos')], check=True)
    subprocess.run([str(root / 'test-macos')], check=True)
