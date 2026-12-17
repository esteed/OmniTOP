"""GPU figures for the GPU page: this PC's, made-up ones for the demo, and remote agents' raw figures read.

This PC (Windows), all without administrator rights:

- D3DKMT, what Task Manager reads: each adapter's name, memory sizes, PCI IDs and bus,
  driver version; and, from drivers that report them (WDDM 2.4 and later), its
  temperature with the level throttling starts at and its maximum, fan speed and its
  maximum, power as a share of the most it draws, memory clock, memory and PCIe
  bandwidth, and each engine's clock and voltage.
- Performance counters ("GPU Engine", "GPU Adapter Memory", "GPU Process Memory"):
  each engine's utilization, overall and by process; dedicated and shared memory in
  use and committed, overall and by process.
- NVML (nvml.dll, which NVIDIA's driver installs): power in watts and its limit,
  graphics, SM, memory and video clocks and their maximums, GPU and memory controller
  load, encoder and decoder load, encoder sessions and frame rate, fan speed, PCIe
  traffic and link, performance state, why clocks are held back, temperature limits.

This PC (a Mac, Apple silicon), also without administrator rights: sysmon's IOReport
readings — the share of time the GPU spends busy, under its engines' names (3D, tiler,
renderer), and its power draw — and the IOGPU driver's own statistics: the memory
wired for the GPU and the pool allocated to it.

Remote machines send raw figures that are read here: a Windows agent's performance
counters (its "counters" feed), a Linux agent's nvidia-smi columns, and AMD's and
Intel's files under /sys (its "nvidia" and "files" feeds).

Every reading is one adapter's: {"key", "name", "vendor", "driver", "vram",
"sharedMax", "used", "shared", "committed", "engines": [[type, %]], "nodes":
[[engine, %, MHz or None]], "procs": [[name, pid, %, dedicated, shared]], "m": {what:
value}}. Whatever isn't known is left out, or None.
"""
from __future__ import annotations

import ctypes
import math
import os
import random
import re
import sys
import threading
import time
from ctypes import wintypes
from functools import lru_cache

VENDORS = {0x10DE: "NVIDIA", 0x1002: "AMD", 0x1022: "AMD", 0x8086: "Intel", 0x1414: "Microsoft", 0x5143: "Qualcomm"}
ENGINE_ORDER = ["3D", "Compute", "Copy", "Video decode", "Video encode", "Video processing"]
TOP_PROCS = 12
# Why NVIDIA's clocks are held back, by bit (nvmlClocksThrottleReasons)
THROTTLE = [(0x1, "idle"), (0x2, "application clocks"), (0x4, "power limit"), (0x8, "hardware slowdown"),
            (0x10, "sync boost"), (0x20, "too hot (software)"), (0x40, "too hot (hardware)"),
            (0x80, "power brake"), (0x100, "display clocks")]
PCIE_GEN_GBS = {1: 0.25, 2: 0.5, 3: 0.985, 4: 1.969, 5: 3.938, 6: 7.563}   # GB/s per lane, each way


def engine_label(kind: str) -> str:
    k = kind.lower().replace(" ", "").replace("_", "")
    if k.startswith(("compute", "cuda")):
        return "Compute"
    return {"3d": "3D", "graphics": "3D", "copy": "Copy", "videodecode": "Video decode", "videoencode": "Video encode",
            "videoprocessing": "Video processing", "vr": "VR", "security": "Security"}.get(k, kind.replace("_", " "))


def _order(label: str) -> tuple:
    return (ENGINE_ORDER.index(label) if label in ENGINE_ORDER else 99, label)


def _num(text):
    """A number from a feed's text, or None ("[N/A]", "[Not Supported]", "")."""
    try:
        v = float(str(text).strip())
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Performance counters, this PC's or a Windows agent's
# ---------------------------------------------------------------------------
PDH = {
    "engine": r"\GPU Engine(*)\Utilization Percentage",
    "dedicated": r"\GPU Adapter Memory(*)\Dedicated Usage",
    "shared": r"\GPU Adapter Memory(*)\Shared Usage",
    "committed": r"\GPU Adapter Memory(*)\Total Committed",
    "pdedicated": r"\GPU Process Memory(*)\Dedicated Usage",
    "pshared": r"\GPU Process Memory(*)\Shared Usage",
}
_INST = re.compile(r"(?:pid_(\d+)_)?luid_0x([0-9a-fA-F]+)_0x([0-9a-fA-F]+)_phys_(\d+)(?:_eng_(\d+)_engtype_(\w*))?")


def luid_key(high: int, low: int) -> str:
    return "%08x_%08x" % (high & 0xFFFFFFFF, low & 0xFFFFFFFF)


@lru_cache(maxsize=16384)
def _parse(inst: str) -> tuple | None:
    """A counter instance's (PID or None, adapter key, engine number or None, engine label or None).
    The same names come back every sample, so they're read once."""
    m = _INST.match(inst)
    if not m:
        return None
    eng = m.group(5)
    return (int(m.group(1)) if m.group(1) else None, luid_key(int(m.group(2), 16), int(m.group(3), 16)),
            None if eng is None else int(eng), None if eng is None else engine_label(m.group(6) or "Other"))


def from_counters(data: dict, names=lambda pid: "") -> dict[str, dict]:
    """Per adapter (by LUID key): what the GPU counters say. data: {PDH key: {instance: value}}."""
    out: dict[str, dict] = {}

    def adapter(key: str) -> dict:
        return out.setdefault(key, {"nodes": {}, "procs": {}, "used": None, "shared": None, "committed": None})

    for inst, v in data.get("engine", {}).items():
        p = _parse(inst)
        if not p or p[2] is None:
            continue
        pid, key, n, label = p
        a = adapter(key)
        node = a["nodes"].setdefault(n, [label, 0.0])
        node[1] += v
        if pid is not None:
            pr = a["procs"].setdefault(pid, {"eng": {}, "ded": 0.0, "sh": 0.0})
            pr["eng"][n] = pr["eng"].get(n, 0.0) + v
    for key, field in (("dedicated", "used"), ("shared", "shared"), ("committed", "committed")):
        for inst, v in data.get(key, {}).items():
            p = _parse(inst)
            if p and p[0] is None:
                a = adapter(p[1])
                a[field] = (a[field] or 0) + v
    for key, field in (("pdedicated", "ded"), ("pshared", "sh")):
        for inst, v in data.get(key, {}).items():
            p = _parse(inst)
            if p and p[0] is not None:
                pr = adapter(p[1])["procs"].setdefault(p[0], {"eng": {}, "ded": 0.0, "sh": 0.0})
                pr[field] += v
    final = {}
    for key, a in out.items():
        nodes = {n: [label, min(100.0, v)] for n, (label, v) in a["nodes"].items()}
        by_type: dict[str, float] = {}
        for label, v in nodes.values():
            by_type[label] = max(by_type.get(label, 0.0), v)
        engines = sorted(((k, v) for k, v in by_type.items() if k in ENGINE_ORDER or v >= 0.5), key=lambda kv: _order(kv[0]))
        # Several engines of a type: number them ("Copy 1"); a lone one keeps its type's name
        count: dict[str, int] = {}
        for label, _ in nodes.values():
            count[label] = count.get(label, 0) + 1
        seen: dict[str, int] = {}
        listed = []
        for n in sorted(nodes, key=lambda n: (_order(nodes[n][0]), n)):
            label, v = nodes[n]
            seen[label] = seen.get(label, 0) + 1
            listed.append([n, label if count[label] == 1 else "%s %d" % (label, seen[label] - 1), round(v, 1)])
        procs = []
        for pid, p in a["procs"].items():
            busiest = max(p["eng"].items(), key=lambda kv: kv[1], default=(None, 0.0))
            util = min(100.0, busiest[1])
            if util < 0.05 and p["ded"] < (1 << 20) and p["sh"] < (1 << 20):
                continue
            procs.append([names(pid) or "PID %d" % pid, pid, round(util, 1), int(p["ded"]), int(p["sh"]),
                          nodes.get(busiest[0], ["", 0])[0] if util >= 0.05 else ""])
        procs.sort(key=lambda r: (-r[2], -r[3]))
        final[key] = {"engines": [[k, round(v, 1)] for k, v in engines], "nodes": listed, "procs": procs[:TOP_PROCS],
                      "used": None if a["used"] is None else int(a["used"]),
                      "shared": None if a["shared"] is None else int(a["shared"]),
                      "committed": None if a["committed"] is None else int(a["committed"])}
    return final


# ---------------------------------------------------------------------------
# D3DKMT
# ---------------------------------------------------------------------------
UINT, ULONG, U64 = wintypes.UINT, wintypes.ULONG, ctypes.c_uint64


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _ADAPTERINFO(ctypes.Structure):
    _fields_ = [("hAdapter", UINT), ("AdapterLuid", _LUID), ("NumOfSources", ULONG), ("bPrecise", wintypes.BOOL)]


class _ENUM2(ctypes.Structure):
    _fields_ = [("NumAdapters", ULONG), ("pAdapters", ctypes.POINTER(_ADAPTERINFO))]


class _QAI(ctypes.Structure):
    _fields_ = [("hAdapter", UINT), ("Type", UINT), ("pData", ctypes.c_void_p), ("Size", UINT)]


class _SEGSIZE(ctypes.Structure):
    _fields_ = [("Dedicated", U64), ("DedicatedSystem", U64), ("Shared", U64)]


class _REGINFO(ctypes.Structure):
    _fields_ = [("AdapterString", ctypes.c_wchar * 260), ("BiosString", ctypes.c_wchar * 260),
                ("DacType", ctypes.c_wchar * 260), ("ChipType", ctypes.c_wchar * 260)]


class _DEVICE_IDS(ctypes.Structure):
    _fields_ = [("PhysicalAdapterIndex", UINT), ("VendorID", UINT), ("DeviceID", UINT), ("SubVendorID", UINT),
                ("SubSystemID", UINT), ("RevisionID", UINT), ("BusType", UINT)]


class _ADDRESS(ctypes.Structure):
    _fields_ = [("BusNumber", UINT), ("DeviceNumber", UINT), ("FunctionNumber", UINT)]


class _ADAPTER_PERF(ctypes.Structure):
    _fields_ = [("PhysicalAdapterIndex", ctypes.c_uint32), ("MemoryFrequency", U64), ("MaxMemoryFrequency", U64),
                ("MaxMemoryFrequencyOC", U64), ("MemoryBandwidth", U64), ("PCIEBandwidth", U64), ("FanRPM", ULONG),
                ("Power", ULONG), ("Temperature", ULONG), ("PowerStateOverride", ctypes.c_ubyte)]


class _ADAPTER_CAPS(ctypes.Structure):
    _fields_ = [("PhysicalAdapterIndex", ctypes.c_uint32), ("MaxMemoryBandwidth", U64), ("MaxPCIEBandwidth", U64),
                ("MaxFanRPM", ULONG), ("TemperatureMax", ULONG), ("TemperatureWarning", ULONG)]


class _NODE_PERF(ctypes.Structure):
    _fields_ = [("NodeOrdinal", ctypes.c_uint32), ("PhysicalAdapterIndex", ctypes.c_uint32), ("Frequency", U64),
                ("MaxFrequency", U64), ("MaxFrequencyOC", U64), ("Voltage", ULONG), ("VoltageMax", ULONG),
                ("VoltageMaxOC", ULONG), ("MaxTransitionLatency", U64)]


QAI_SEGMENTSIZE, QAI_ADDRESS, QAI_REGISTRY, QAI_DEVICEIDS, QAI_KMD_VERSION = 3, 6, 8, 31, 49
QAI_NODEPERF, QAI_ADAPTERPERF, QAI_ADAPTERCAPS = 61, 62, 63


class D3dkmt:
    """This PC's display adapters, kept open, and their perf data."""

    def __init__(self) -> None:
        gdi = ctypes.WinDLL("gdi32")
        self._enum, self._query, self._close = gdi.D3DKMTEnumAdapters2, gdi.D3DKMTQueryAdapterInfo, gdi.D3DKMTCloseAdapter
        self._enum.argtypes = [ctypes.POINTER(_ENUM2)]
        self._query.argtypes = [ctypes.POINTER(_QAI)]
        self._close.argtypes = [ctypes.POINTER(UINT)]
        self._enum.restype = self._query.restype = self._close.restype = ctypes.c_long
        self.adapters: list[dict] = []
        e = _ENUM2()
        if self._enum(ctypes.byref(e)) or not e.NumAdapters:
            return
        infos = (_ADAPTERINFO * e.NumAdapters)()
        e.pAdapters = infos
        if self._enum(ctypes.byref(e)):
            return
        for a in infos[:e.NumAdapters]:
            h = a.hAdapter
            seg, reg, ids, addr, kmd = _SEGSIZE(), _REGINFO(), _DEVICE_IDS(), _ADDRESS(), ctypes.c_longlong()
            self.q(h, QAI_SEGMENTSIZE, seg)
            name = reg.AdapterString.strip() if self.q(h, QAI_REGISTRY, reg) == 0 else ""
            vendor = ids.VendorID if self.q(h, QAI_DEVICEIDS, ids) == 0 else 0
            driver = ".".join(str((kmd.value >> s) & 0xFFFF) for s in (48, 32, 16, 0)) if self.q(h, QAI_KMD_VERSION, kmd) == 0 else ""
            caps = _ADAPTER_CAPS()
            self.adapters.append({
                "h": h, "key": luid_key(a.AdapterLuid.HighPart, a.AdapterLuid.LowPart), "name": name,
                "vendor": VENDORS.get(vendor, "%04x" % vendor if vendor else ""), "vendorId": vendor,
                "device": (vendor, ids.DeviceID, ids.SubSystemID), "bus": addr.BusNumber if self.q(h, QAI_ADDRESS, addr) == 0 else None,
                "vram": int(seg.Dedicated), "sharedMax": int(seg.Shared), "driver": driver,
                "caps": caps if self.q(h, QAI_ADAPTERCAPS, caps) == 0 else None})

    def q(self, h: int, kind: int, s) -> int:
        r = _QAI(h, kind, ctypes.cast(ctypes.byref(s), ctypes.c_void_p), ctypes.sizeof(s))
        return self._query(ctypes.byref(r))

    def perf(self, a: dict) -> _ADAPTER_PERF | None:
        p = _ADAPTER_PERF()
        return p if self.q(a["h"], QAI_ADAPTERPERF, p) == 0 else None

    def node(self, a: dict, ordinal: int) -> _NODE_PERF | None:
        p = _NODE_PERF(ordinal)
        return p if self.q(a["h"], QAI_NODEPERF, p) == 0 else None

    def close(self) -> None:
        for a in self.adapters:
            self._close(ctypes.byref(UINT(a["h"])))
        self.adapters = []


# ---------------------------------------------------------------------------
# NVML
# ---------------------------------------------------------------------------
class _NvUtil(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _NvMem(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _NvPci(ctypes.Structure):
    _fields_ = [("busIdLegacy", ctypes.c_char * 16), ("domain", ctypes.c_uint), ("bus", ctypes.c_uint),
                ("device", ctypes.c_uint), ("pciDeviceId", ctypes.c_uint), ("pciSubSystemId", ctypes.c_uint),
                ("busId", ctypes.c_char * 32)]


class Nvml:
    """NVIDIA's management library, if its driver installed it. devices: [(handle, name, bus)]."""

    def __init__(self) -> None:
        here = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "nvml.dll")
        alt = os.path.join(os.environ.get("ProgramFiles") or r"C:\Program Files", "NVIDIA Corporation", "NVSMI", "nvml.dll")
        self.lib = ctypes.CDLL(here if os.path.exists(here) else alt)
        if self.lib.nvmlInit_v2():
            raise OSError("NVML didn't start")
        n = ctypes.c_uint()
        self.lib.nvmlDeviceGetCount_v2(ctypes.byref(n))
        self.devices = []
        for i in range(n.value):
            d = ctypes.c_void_p()
            if self.lib.nvmlDeviceGetHandleByIndex_v2(i, ctypes.byref(d)):
                continue
            name = ctypes.create_string_buffer(96)
            self.lib.nvmlDeviceGetName(d, name, 96)
            pci = _NvPci()
            bus = pci.bus if self.lib.nvmlDeviceGetPciInfo_v3(d, ctypes.byref(pci)) == 0 else None
            self.devices.append((d, name.value.decode("utf-8", "replace"), bus))
        drv = ctypes.create_string_buffer(80)
        self.driver = drv.value.decode() if self.lib.nvmlSystemGetDriverVersion(drv, 80) == 0 else ""
        self.fixed: dict[int, dict] = {}       # per device: what doesn't change
        # PCIe traffic: NVML counts it over a short window, so each call waits 20-30 ms (without
        # using the CPU). A thread of its own reads it while read() is being called, so read() doesn't wait.
        self._pcie: dict[int, tuple] = {}      # per device: (sent, received) KB/s, or None
        self._pcie_lock = threading.Lock()
        self._pcie_thread: threading.Thread | None = None
        self._pcie_wanted = 0.0
        self._closing = False

    def _u(self, fn, *args) -> int | None:
        v = ctypes.c_uint()
        return v.value if fn(*args, ctypes.byref(v)) == 0 else None

    def _pcie_loop(self) -> None:
        while True:
            with self._pcie_lock:
                if self._closing or time.monotonic() - self._pcie_wanted > 2.0:   # not read lately: stop
                    self._pcie_thread = None
                    return
            for d, _, _ in self.devices:
                self._pcie[d.value] = (self._u(self.lib.nvmlDeviceGetPcieThroughput, d, 0),
                                       self._u(self.lib.nvmlDeviceGetPcieThroughput, d, 1))
            time.sleep(0.02)

    def pcie(self, d) -> tuple:
        """The latest (sent, received) KB/s the PCIe thread read for a device, starting it if need be."""
        with self._pcie_lock:
            self._pcie_wanted = time.monotonic()
            if self._pcie_thread is None and not self._closing:
                self._pcie_thread = threading.Thread(target=self._pcie_loop, name="nvml-pcie", daemon=True)
                self._pcie_thread.start()
        return self._pcie.get(d.value, (None, None))

    def read(self, d) -> dict:
        lib, u, m = self.lib, self._u, {}
        fixed = self.fixed.get(d.value)
        if fixed is None:
            fixed = self.fixed[d.value] = {k: v for k, v in {
                "powerLimitW": (u(lib.nvmlDeviceGetEnforcedPowerLimit, d) or 0) / 1000 or None,
                "clockGrMax": u(lib.nvmlDeviceGetMaxClockInfo, d, 0), "clockSmMax": u(lib.nvmlDeviceGetMaxClockInfo, d, 1),
                "clockMemMax": u(lib.nvmlDeviceGetMaxClockInfo, d, 2), "clockVideoMax": u(lib.nvmlDeviceGetMaxClockInfo, d, 3),
                "pcieGenMax": u(lib.nvmlDeviceGetMaxPcieLinkGeneration, d), "pcieWidthMax": u(lib.nvmlDeviceGetMaxPcieLinkWidth, d),
                "tempSlow": u(lib.nvmlDeviceGetTemperatureThreshold, d, 1), "tempShut": u(lib.nvmlDeviceGetTemperatureThreshold, d, 0),
            }.items() if v is not None}
        m.update(fixed)
        m["temp"] = u(lib.nvmlDeviceGetTemperature, d, 0)
        mw = u(lib.nvmlDeviceGetPowerUsage, d)
        m["powerW"] = None if mw is None else mw / 1000
        m["fanPct"] = u(lib.nvmlDeviceGetFanSpeed, d)
        for key, clock in (("clockGr", 0), ("clockSm", 1), ("clockMem", 2), ("clockVideo", 3)):
            m[key] = u(lib.nvmlDeviceGetClockInfo, d, clock)
        util = _NvUtil()
        if lib.nvmlDeviceGetUtilizationRates(d, ctypes.byref(util)) == 0:
            m["util"], m["memUtil"] = util.gpu, util.memory
        period = ctypes.c_uint()
        v = ctypes.c_uint()
        if lib.nvmlDeviceGetEncoderUtilization(d, ctypes.byref(v), ctypes.byref(period)) == 0:
            m["enc"] = v.value
        if lib.nvmlDeviceGetDecoderUtilization(d, ctypes.byref(v), ctypes.byref(period)) == 0:
            m["dec"] = v.value
        sessions, fps, latency = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
        if lib.nvmlDeviceGetEncoderStats(d, ctypes.byref(sessions), ctypes.byref(fps), ctypes.byref(latency)) == 0:
            m["encSessions"], m["encFps"] = sessions.value, fps.value
            m["encLatency"] = latency.value if sessions.value else None
        tx, rx = self.pcie(d)
        m["pcieTx"] = None if tx is None else tx * 1024
        m["pcieRx"] = None if rx is None else rx * 1024
        m["pcieGen"] = u(lib.nvmlDeviceGetCurrPcieLinkGeneration, d)
        m["pcieWidth"] = u(lib.nvmlDeviceGetCurrPcieLinkWidth, d)
        ps = u(lib.nvmlDeviceGetPerformanceState, d)
        m["pstate"] = None if ps is None or ps > 15 else "P%d" % ps
        reasons = ctypes.c_ulonglong()
        if lib.nvmlDeviceGetCurrentClocksThrottleReasons(d, ctypes.byref(reasons)) == 0:
            m["throttle"] = [word for bit, word in THROTTLE if reasons.value & bit] or ["none"]
        mem = _NvMem()
        if lib.nvmlDeviceGetMemoryInfo(d, ctypes.byref(mem)) == 0:
            m["vramUsed"] = int(mem.used)
        if m.get("powerW") is not None and m.get("powerLimitW"):
            m["powerPct"] = round(100 * m["powerW"] / m["powerLimitW"], 1)
        return {k: v for k, v in m.items() if v is not None}

    def close(self) -> None:
        with self._pcie_lock:
            self._closing = True
            thread = self._pcie_thread
        if thread is not None:
            thread.join(0.5)                   # mid-call, it finishes within ~60 ms
        try:
            self.lib.nvmlShutdown()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# This PC
# ---------------------------------------------------------------------------
class LocalGpus:
    """This PC's GPUs, sampled when asked. sample() -> [adapter reading]."""

    def __init__(self, names) -> None:
        import sysmon                                      # Windows only, as this is
        self.names = names
        self.kmt = D3dkmt()
        self.counters = sysmon.Counters(PDH)
        try:
            self.nvml = Nvml()
        except (OSError, AttributeError):
            self.nvml = None
        self.last_bw: dict[str, tuple] = {}
        self.node_perf: dict[tuple, object] = {}       # (adapter key, engine) -> its clock and voltage, as last asked
        self.node_at = 0.0
        # One entry per GPU: the adapter the counters report on (a GPU can appear twice, once as
        # a display adapter), not Microsoft's software renderer, and one with an engine or memory.
        seen = set(from_counters(self.counters.collect(), names))
        real = [a for a in self.kmt.adapters if a["vendorId"] != 0x1414]
        counted = [a for a in real if a["key"] in seen]
        self.adapters = counted + [a for a in real if a["key"] not in seen and a["vram"] >= 64 << 20
                                   and not any(c["device"] == a["device"] for c in counted)]
        if not self.adapters:
            raise OSError("No GPU was found.")
        for a in self.adapters:
            a["nv"] = next((d for d in (self.nvml.devices if self.nvml else []) if a["vendorId"] == 0x10DE
                            and (d[2] == a["bus"] or len(self.nvml.devices) == 1)), None)
            if not a["name"] and a["nv"]:
                a["name"] = a["nv"][1]
            a["name"] = a["name"] or "%s GPU" % (a["vendor"] or "")

    NODE_EVERY = 0.25    # seconds: each engine's clock costs ~0.3 ms of CPU to ask for, so at most 4 times a second

    def sample(self) -> list[dict]:
        pdh = from_counters(self.counters.collect(), self.names)
        fresh = time.monotonic() - self.node_at >= self.NODE_EVERY
        if fresh:
            self.node_at = time.monotonic()
        out = []
        for a in self.adapters:
            c = pdh.get(a["key"], {})
            m: dict = {}
            p = self.kmt.perf(a)
            if p is not None:
                if p.Temperature:
                    m["temp"] = p.Temperature / 10
                if p.FanRPM:
                    m["fanRpm"] = p.FanRPM
                if p.Power:
                    m["powerPct"] = p.Power / 10
                if p.MemoryFrequency:
                    m["clockMem"] = round(p.MemoryFrequency / 1e6)
                if p.MaxMemoryFrequency:
                    m["clockMemMax"] = round(p.MaxMemoryFrequency / 1e6)
                mono = time.monotonic()
                last = self.last_bw.get(a["key"])
                if last and p.MemoryBandwidth >= last[1] and p.PCIEBandwidth >= last[2] and mono > last[0]:
                    dt = mono - last[0]
                    if p.MemoryBandwidth or last[1]:
                        m["memBw"] = (p.MemoryBandwidth - last[1]) / dt
                    if p.PCIEBandwidth or last[2]:
                        m["pcieBw"] = (p.PCIEBandwidth - last[2]) / dt
                self.last_bw[a["key"]] = (mono, p.MemoryBandwidth, p.PCIEBandwidth)
            caps = a["caps"]
            if caps is not None:
                if caps.TemperatureWarning:
                    m["tempWarn"] = caps.TemperatureWarning / 10
                if caps.TemperatureMax:
                    m["tempMax"] = caps.TemperatureMax / 10
                if caps.MaxFanRPM:
                    m["fanRpmMax"] = caps.MaxFanRPM
            nodes = []
            for n, label, util in c.get("nodes", []):
                if fresh or (a["key"], n) not in self.node_perf:
                    self.node_perf[(a["key"], n)] = self.kmt.node(a, n)
                np_ = self.node_perf[(a["key"], n)]
                mhz = round(np_.Frequency / 1e6) if np_ is not None and np_.Frequency else None
                nodes.append([label, util, mhz])
                if np_ is not None and label == "3D":
                    if np_.Frequency and "clockGr" not in m:
                        m["clockGr"] = mhz
                    if np_.MaxFrequency:
                        m.setdefault("clockGrMax", round(np_.MaxFrequency / 1e6))
                    if np_.Voltage:
                        m["voltage"] = np_.Voltage
            if a["nv"] is not None:
                try:
                    m.update(self.nvml.read(a["nv"][0]))       # NVIDIA's own figures, where both have one
                except OSError:
                    pass
            driver = a["driver"]
            if a["nv"] is not None and self.nvml.driver:
                driver = "%s (%s)" % (self.nvml.driver, driver) if driver else self.nvml.driver
            out.append({"key": a["key"], "name": a["name"], "vendor": a["vendor"], "driver": driver,
                        "vram": a["vram"], "sharedMax": a["sharedMax"], "used": c.get("used"), "shared": c.get("shared"),
                        "committed": c.get("committed"), "engines": c.get("engines", []), "nodes": nodes,
                        "procs": c.get("procs", []), "m": m})
        return out

    def close(self) -> None:
        self.kmt.close()
        if self.nvml:
            self.nvml.close()


# ---------------------------------------------------------------------------
# This Mac
# ---------------------------------------------------------------------------
class MacGpus:
    """This Mac's GPU, sampled when asked. sample() -> [adapter reading]."""

    def __init__(self, names) -> None:
        import sysmon                                      # mac only, as this is
        self.mon = sysmon.GpuMonitor(names)

    def sample(self) -> list[dict]:
        d = self.mon.sample()
        m: dict = {}
        if d.get("power") is not None:
            m["powerW"] = d["power"]
        for k in ("wired", "alloc"):
            if d.get(k) is not None:
                m[k] = d[k]
        engines = d.get("engines") or []
        return [{"key": "mac0", "name": d.get("name") or "GPU", "vendor": "Apple",
                 "vram": None, "sharedMax": None, "used": None, "shared": None, "committed": None,
                 "engines": engines, "nodes": [[label, util, None] for label, util in engines],
                 "procs": [], "m": m}]

    def close(self) -> None:
        self.mon.close()


def local_gpus(names):
    """This PC's GPUs: a Mac's through sysmon, or Windows' adapters."""
    if sys.platform == "darwin":
        return MacGpus(names)
    return LocalGpus(names)


# ---------------------------------------------------------------------------
# Remote agents' raw figures
# ---------------------------------------------------------------------------
# What to ask a Windows agent for: the same counters, by their paths
REMOTE_COUNTERS = list(PDH.values())


def from_windows_feed(counters: dict, name: str = "") -> list[dict]:
    """A Windows agent's GPU counters ({path: {instance: value}}) as readings."""
    by_key = {key: counters.get(path, {}) for key, path in PDH.items()}
    out = []
    for key, c in sorted(from_counters(by_key).items(), key=lambda kv: -(kv[1]["used"] or 0)):
        idle = max((v for _, v in c["engines"]), default=0.0) < 0.5
        if (c["used"] or 0) < (1 << 20) and (c["shared"] or 0) < (16 << 20) and idle:
            continue                                       # Windows' software renderer, or a GPU with nothing on it
        out.append({"key": key, "name": name if not out and name else "GPU %d" % (len(out) + 1), "vendor": "", "driver": "",
                    "vram": None, "sharedMax": None, "used": c["used"], "shared": c["shared"], "committed": c["committed"],
                    "engines": c["engines"], "nodes": [[label, util, None] for _, label, util in c["nodes"]],
                    "procs": c["procs"], "m": {}})
    return out


# What to ask a Linux agent for: nvidia-smi's columns (all long-standing ones: an unknown
# one makes nvidia-smi answer nothing), its compute processes, and AMD's and Intel's files.
NVIDIA_FIELDS = ["index", "name", "pci.bus_id", "driver_version", "pstate", "pcie.link.gen.current", "pcie.link.gen.max",
                 "pcie.link.width.current", "pcie.link.width.max", "fan.speed", "memory.total", "memory.used",
                 "utilization.gpu", "utilization.memory", "utilization.encoder", "utilization.decoder",
                 "encoder.stats.sessionCount", "encoder.stats.averageFps", "temperature.gpu", "power.draw", "power.limit",
                 "clocks.gr", "clocks.sm", "clocks.mem", "clocks.video", "clocks.max.gr", "clocks.max.sm", "clocks.max.mem",
                 "clocks_throttle_reasons.active"]   # no clocks.max.video: GB10 (DGX Spark's) driver rejects it, and one unknown field makes nvidia-smi answer nothing
NVIDIA_APPS = ["gpu_bus_id", "pid", "process_name", "used_memory"]
DRM = "/sys/class/drm/card*/device/"
SYSFS_FILES = [DRM + f for f in ("vendor", "device", "product_name", "gpu_busy_percent", "mem_busy_percent",
                                 "mem_info_vram_total", "mem_info_vram_used", "mem_info_vis_vram_used", "mem_info_gtt_total",
                                 "mem_info_gtt_used", "current_link_speed", "current_link_width", "max_link_speed",
                                 "max_link_width", "power_dpm_force_performance_level")] + \
              [DRM + "hwmon/hwmon*/" + f for f in ("name", "temp1_input", "temp1_label", "temp2_input", "temp2_label",
                                                   "temp3_input", "temp3_label", "temp1_crit", "power1_average",
                                                   "power1_input", "power1_cap", "fan1_input", "fan1_max", "pwm1",
                                                   "freq1_input", "freq2_input", "in0_input")] + \
              ["/sys/class/drm/card*/gt_cur_freq_mhz", "/sys/class/drm/card*/gt_max_freq_mhz",
               "/sys/class/drm/card*/gt_act_freq_mhz", "/sys/class/drm/card*/gt_RP0_freq_mhz"]


def linux_feed_spec() -> dict:
    return {"nvidia": {"gpu": NVIDIA_FIELDS, "apps": NVIDIA_APPS}, "files": SYSFS_FILES}


def from_linux_feed(d: dict) -> list[dict]:
    """A Linux agent's nvidia-smi rows and /sys files as readings."""
    out = []
    nv = d.get("nvidia") or {}
    apps: dict[str, list] = {}
    for r in nv.get("apps") or []:
        if len(r) >= 4 and _num(r[1]) is not None:
            apps.setdefault(r[0].strip().lower(), []).append(
                [os.path.basename(r[2].strip()) or "PID %s" % r[1].strip(), int(_num(r[1])), None,
                 int((_num(r[3]) or 0) * 1048576), 0, ""])
    for r in nv.get("gpu") or []:
        if len(r) != len(NVIDIA_FIELDS):
            if len(r) != len(NVIDIA_FIELDS) - 2:
                continue
            # GB10 (DGX Spark's GPU) sometimes leaves the two encoder.stats columns out of its
            # answer entirely, most often while it's busy encoding: put unknowns in their place.
            at = NVIDIA_FIELDS.index("encoder.stats.sessionCount")
            r = r[:at] + ["", ""] + r[at:]
        f = dict(zip(NVIDIA_FIELDS, (x.strip() for x in r)))
        n = {k: _num(v) for k, v in f.items()}
        m = {"temp": n["temperature.gpu"], "powerW": n["power.draw"], "powerLimitW": n["power.limit"],
             "fanPct": n["fan.speed"], "util": n["utilization.gpu"], "memUtil": n["utilization.memory"],
             "enc": n["utilization.encoder"], "dec": n["utilization.decoder"],
             "encSessions": n["encoder.stats.sessionCount"], "encFps": n["encoder.stats.averageFps"],
             "clockGr": n["clocks.gr"], "clockSm": n["clocks.sm"], "clockMem": n["clocks.mem"], "clockVideo": n["clocks.video"],
             "clockGrMax": n["clocks.max.gr"], "clockSmMax": n["clocks.max.sm"], "clockMemMax": n["clocks.max.mem"],
             "pcieGen": n["pcie.link.gen.current"], "pcieGenMax": n["pcie.link.gen.max"],
             "pcieWidth": n["pcie.link.width.current"], "pcieWidthMax": n["pcie.link.width.max"],
             "pstate": f["pstate"] if re.match(r"P\d+\Z", f["pstate"]) else None}
        reasons = f["clocks_throttle_reasons.active"]
        if reasons.startswith("0x"):
            bits = int(reasons, 16)
            m["throttle"] = [word for bit, word in THROTTLE if bits & bit] or ["none"]
        if m["powerW"] is not None and m["powerLimitW"]:
            m["powerPct"] = round(100 * m["powerW"] / m["powerLimitW"], 1)
        engines = [[label, v] for label, v in (("3D", m["util"]), ("Video encode", m["enc"]), ("Video decode", m["dec"]))
                   if v is not None]
        total, used = n["memory.total"], n["memory.used"]
        procs = apps.get(f["pci.bus_id"].lower(), [])
        procs.sort(key=lambda p: -p[3])
        out.append({"key": "nv%s" % f["index"], "name": f["name"], "vendor": "NVIDIA", "driver": f["driver_version"],
                    "vram": None if total is None else int(total * 1048576), "sharedMax": None,
                    "used": None if used is None else int(used * 1048576), "shared": None, "committed": None,
                    "engines": engines, "nodes": [[label, v, None] for label, v in engines], "procs": procs[:TOP_PROCS],
                    "m": {k: v for k, v in m.items() if v is not None}})
    files = d.get("files") or {}
    cards: dict[str, dict] = {}
    for path, text in files.items():
        mm = re.match(r"/sys/class/drm/(card\d+)/(.*)", path)
        if mm:
            cards.setdefault(mm.group(1), {})[mm.group(2)] = text.strip()
    for card, f in sorted(cards.items()):
        vendor = int(f.get("device/vendor", "0"), 16) if re.match(r"0x[0-9a-fA-F]+\Z", f.get("device/vendor", "")) else 0
        if vendor == 0x10DE and nv.get("gpu"):
            continue                                       # nvidia-smi's already
        hw = {re.sub(r"device/hwmon/hwmon\d+/", "", k): v for k, v in f.items() if "/hwmon/" in k}
        dev = {k[len("device/"):]: v for k, v in f.items() if k.startswith("device/") and "/hwmon/" not in k}
        gt = {k: v for k, v in f.items() if k.startswith("gt_")}
        if not (hw or "gpu_busy_percent" in dev or "mem_info_vram_total" in dev or gt):
            continue
        num = lambda src, key: _num(src.get(key))
        m: dict = {}
        temps = {}
        for i in (1, 2, 3):
            v = num(hw, "temp%d_input" % i)
            if v is not None:
                temps[(hw.get("temp%d_label" % i) or "temp%d" % i).lower()] = v / 1000
        if temps:
            m["temp"] = temps.get("edge", temps.get("temp1", next(iter(temps.values()))))
            if "junction" in temps:
                m["tempHot"] = temps["junction"]
            if "mem" in temps:
                m["memTemp"] = temps["mem"]
        crit = num(hw, "temp1_crit")
        if crit:
            m["tempMax"] = crit / 1000
        power = num(hw, "power1_average") or num(hw, "power1_input")
        if power is not None:
            m["powerW"] = power / 1e6
        cap = num(hw, "power1_cap")
        if cap:
            m["powerLimitW"] = cap / 1e6
            if power is not None:
                m["powerPct"] = round(100 * power / cap, 1)
        if num(hw, "fan1_input") is not None:
            m["fanRpm"] = num(hw, "fan1_input")
        if num(hw, "fan1_max"):
            m["fanRpmMax"] = num(hw, "fan1_max")
        if num(hw, "pwm1") is not None:
            m["fanPct"] = round(num(hw, "pwm1") * 100 / 255)
        if num(hw, "freq1_input"):
            m["clockGr"] = round(num(hw, "freq1_input") / 1e6)
        if num(hw, "freq2_input"):
            m["clockMem"] = round(num(hw, "freq2_input") / 1e6)
        if num(hw, "in0_input"):
            m["voltage"] = num(hw, "in0_input")
        if num(gt, "gt_act_freq_mhz") or num(gt, "gt_cur_freq_mhz"):
            m["clockGr"] = num(gt, "gt_act_freq_mhz") or num(gt, "gt_cur_freq_mhz")
        if num(gt, "gt_max_freq_mhz"):
            m["clockGrMax"] = num(gt, "gt_max_freq_mhz")
        busy, mbusy = num(dev, "gpu_busy_percent"), num(dev, "mem_busy_percent")
        if busy is not None:
            m["util"] = busy
        if mbusy is not None:
            m["memUtil"] = mbusy
        speed = re.match(r"([\d.]+) GT/s", dev.get("current_link_speed", ""))
        if speed:
            m["pcieGen"] = {2.5: 1, 5.0: 2, 8.0: 3, 16.0: 4, 32.0: 5, 64.0: 6}.get(float(speed.group(1)))
        if num(dev, "current_link_width"):
            m["pcieWidth"] = num(dev, "current_link_width")
        top = re.match(r"([\d.]+) GT/s", dev.get("max_link_speed", ""))
        if top:
            m["pcieGenMax"] = {2.5: 1, 5.0: 2, 8.0: 3, 16.0: 4, 32.0: 5, 64.0: 6}.get(float(top.group(1)))
        if num(dev, "max_link_width"):
            m["pcieWidthMax"] = num(dev, "max_link_width")
        total, used = num(dev, "mem_info_vram_total"), num(dev, "mem_info_vram_used")
        name = dev.get("product_name") or ("%s graphics" % VENDORS.get(vendor, "")).strip() or hw.get("name", card)
        engines = [["3D", busy]] if busy is not None else []
        out.append({"key": card, "name": name, "vendor": VENDORS.get(vendor, ""), "driver": hw.get("name", ""),
                    "vram": None if total is None else int(total), "sharedMax": _num(dev.get("mem_info_gtt_total")),
                    "used": None if used is None else int(used), "shared": _num(dev.get("mem_info_gtt_used")),
                    "committed": None, "engines": engines, "nodes": [[label, v, m.get("clockGr")] for label, v in engines],
                    "procs": [], "m": {k: v for k, v in m.items() if v is not None}})
    return out


# ---------------------------------------------------------------------------
# The demo's
# ---------------------------------------------------------------------------
class DemoGpus:
    """A made-up 24 GB card under a game and a video encode, for the demo and its machines."""

    PROCS = [("game", 0.62, 0.7), ("obs64", 0.08, 0.05), ("chrome", 0.04, 0.07), ("dwm", 0.03, 0.05),
             ("msedgewebview2", 0.01, 0.03), ("explorer", 0.005, 0.02)]

    def __init__(self, seed: int = 0, name: str = "Simulated GPU 24 GB") -> None:
        self.rng = random.Random(seed or None)
        self.name, self.t0 = name, time.monotonic()
        self.last = self.t0
        self.load, self.vram_used = 0.55, 9.0e9

    def sample(self) -> list[dict]:
        rng, now = self.rng, time.monotonic()
        t, dt = now - self.t0, min(2.0, max(0.01, now - self.last))
        self.last = now
        # Random walks step by sqrt(dt), so they wander as fast at any sample rate.
        self.load = min(0.99, max(0.05, self.load + rng.gauss(0, 0.04 * math.sqrt(dt)) + 0.02 * dt * math.sin(t / 9)))
        self.vram_used = min(22e9, max(4e9, self.vram_used + rng.gauss(0, 0.05e9 * math.sqrt(dt))))
        load, gb = self.load, 1 << 30
        temp = 38 + 40 * load + rng.gauss(0, 0.4)
        power = 40 + 300 * load + rng.gauss(0, 4)
        enc = max(0.0, 22 + rng.gauss(0, 3))
        engines = [["3D", round(100 * load, 1)], ["Compute", round(max(0.0, 8 + rng.gauss(0, 2)), 1)],
                   ["Copy", round(max(0.0, 4 + 6 * load + rng.gauss(0, 1)), 1)], ["Video decode", 0.0],
                   ["Video encode", round(enc, 1)], ["Video processing", 0.0]]
        procs = []
        for name, share, mem in self.PROCS:
            procs.append([name, 1000 + len(procs), round(min(100.0, 100 * load * share / 0.62 * (0.9 + 0.2 * rng.random())), 1),
                          int(self.vram_used * mem), int(0.05 * gb * mem * 4), "3D" if name != "obs64" else "Video encode"])
        m = {"temp": round(temp, 1), "tempWarn": 83.0, "tempMax": 93.0, "fanRpm": round(900 + 1800 * load ** 2),
             "fanRpmMax": 4200, "fanPct": round(25 + 55 * load ** 2), "powerW": round(power, 1), "powerLimitW": 350.0,
             "powerPct": round(100 * power / 350, 1), "clockGr": round(1400 + 600 * load), "clockGrMax": 2100,
             "clockSm": round(1400 + 600 * load), "clockSmMax": 2100, "clockMem": 9751, "clockMemMax": 9751,
             "clockVideo": round(1200 + 500 * load), "clockVideoMax": 1950, "util": round(100 * load), "memUtil": round(45 * load),
             "enc": round(enc), "dec": 0, "encSessions": 1, "encFps": 60, "pcieTx": 2e8 * load + 5e6, "pcieRx": 6e8 * load + 1e7,
             "pcieGen": 4, "pcieGenMax": 4, "pcieWidth": 16, "pcieWidthMax": 16, "pstate": "P0" if load > 0.1 else "P8",
             "throttle": ["power limit"] if power > 330 else ["none"], "tempSlow": 93, "tempShut": 98, "voltage": round(750 + 300 * load)}
        return [{"key": "demo0", "name": self.name, "vendor": "NVIDIA", "driver": "610.88", "vram": 24 * gb,
                 "sharedMax": 64 * gb, "used": int(self.vram_used), "shared": int(0.6 * gb), "committed": int(self.vram_used * 1.1),
                 "engines": engines, "nodes": [[k, v, m["clockGr"] if k == "3D" else None] for k, v in engines],
                 "procs": procs, "m": m}]
