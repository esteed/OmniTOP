"""OmniTOP server.

Counts TCP/UDP bytes per port on this machine — with the
Microsoft-Windows-Kernel-Network ETW provider on Windows, or a libpcap/BPF
capture on macOS (both need administrator rights) — and streams the counts
to a browser view over Server-Sent Events.

    python server.py           live capture (asks for elevation)
    python server.py --demo    simulated traffic, no elevation needed

No third-party packages: the capture is driven through ctypes, the web
server is the standard library's http.server.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import random
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

import discover
import latency
import netwatch
import perfmon
import pushinstall
import settings as app_settings
import sysmon

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

# The app's version, shown in the tab bar. Raise it for each release; build.py
# reads it from here and stamps it into the exe's file properties.
VERSION = "2.11.1"

# In the packaged exe the web files are unpacked next to the bundled modules.
HERE = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(HERE, "web")
LINUX_AGENT = os.path.join(HERE, "linux", "omnitop-agent.py")


def linux_agent_version() -> str:
    """The version of the Linux and macOS agent this has with it (what the Remote tab offers to update to)."""
    try:
        with open(LINUX_AGENT, encoding="utf-8") as f:
            m = re.search(r'^VERSION = "([^"]+)"', f.read(), re.M)
        return m.group(1) if m else VERSION
    except OSError:
        return VERSION
DEFAULT_PORT = 8787
RATES = (20, 10, 5, 2, 1)   # samples a second the view can choose from
DEFAULT_RATE = 20
FASTEST_TICK = 1 / max(RATES)
SESSION_NAME = "PortTrafficViz"   # from when the app was called Port traffic

TCP, UDP = 0, 1


# ---------------------------------------------------------------------------
# Byte accumulation
# ---------------------------------------------------------------------------

class Accumulator:
    """Collects bytes per port between ticks.

    Each port maps to [tcp_local, tcp_remote, udp_local, udp_remote, last_pid]:
    bytes where the port was this machine's end of the connection, and bytes
    where it was the peer's end (443 for a browser talking to a website).

    Traffic this app causes itself (the stream from its server to its window,
    and anything its own processes send) is kept apart, so the view can show
    it separately or leave it out.

    The traffic of each adapter in `views` (keys the capture tags traffic with) is
    also kept apart, for whoever looks at only that adapter.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.views: frozenset = frozenset()
        self._reset()

    def _reset(self) -> None:
        self._all = ({}, {}, [0, 0, 0, 0, 0])   # ports, own ports, (in, out, own in, own out, events)
        self._by = {key: ({}, {}, [0, 0, 0, 0, 0]) for key in self.views}

    def watch(self, views) -> None:
        """Keep these adapters' traffic apart too, from now on."""
        with self._lock:
            self.views = frozenset(v for v in views if v is not None)
            for key in self.views:
                self._by.setdefault(key, ({}, {}, [0, 0, 0, 0, 0]))

    @staticmethod
    def _put(into, lport: int, rport: int, size: int, proto: int, outbound: bool, pid: int, own: bool) -> None:
        ports = into[1] if own else into[0]
        if lport:
            e = ports.get(lport)
            if e is None:
                e = ports[lport] = [0, 0, 0, 0, 0]
            e[proto * 2] += size
            e[4] = pid
        if rport:
            e = ports.get(rport)
            if e is None:
                e = ports[rport] = [0, 0, 0, 0, 0]
            e[proto * 2 + 1] += size
            e[4] = pid
        t = into[2]
        k = 1 if outbound else 0
        t[k] += size
        if own:
            t[2 + k] += size
        t[4] += 1

    def add(self, lport: int, rport: int, size: int, proto: int, outbound: bool, pid: int,
            own: bool = False, adapter=None) -> None:
        with self._lock:
            self._put(self._all, lport, rport, size, proto, outbound, pid, own)
            if adapter is not None and adapter in self._by:
                self._put(self._by[adapter], lport, rport, size, proto, outbound, pid, own)

    def drain(self, view=None):
        """(ports, own ports, (in, out, own in, own out, events)) since the last call: of every adapter, or of one."""
        return self.drain_views()[view if view in self.views else None]

    def drain_views(self) -> dict:
        """{None: every adapter's, adapter: its own, ...} as drain gives them, since the last call."""
        with self._lock:
            out = {None: (self._all[0], self._all[1], tuple(self._all[2]))}
            for key, b in self._by.items():
                out[key] = (b[0], b[1], tuple(b[2]))
            self._reset()
        return out


# ---------------------------------------------------------------------------
# ETW plumbing (ctypes; layouts are the 64-bit ones)
# ---------------------------------------------------------------------------

ULONG = wintypes.ULONG
ULONG64 = ctypes.c_uint64
USHORT = wintypes.USHORT


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text: str) -> "GUID":
        u = uuid.UUID(text)
        g = cls(u.time_low, u.time_mid, u.time_hi_version)
        ctypes.memmove(g.Data4, u.bytes[8:], 8)
        return g


class WNODE_HEADER(ctypes.Structure):
    _fields_ = [("BufferSize", ULONG), ("ProviderId", ULONG), ("HistoricalContext", ULONG64),
                ("TimeStamp", ctypes.c_int64), ("Guid", GUID), ("ClientContext", ULONG),
                ("Flags", ULONG)]


class EVENT_TRACE_PROPERTIES(ctypes.Structure):
    _fields_ = [("Wnode", WNODE_HEADER), ("BufferSize", ULONG), ("MinimumBuffers", ULONG),
                ("MaximumBuffers", ULONG), ("MaximumFileSize", ULONG), ("LogFileMode", ULONG),
                ("FlushTimer", ULONG), ("EnableFlags", ULONG), ("AgeLimit", wintypes.LONG),
                ("NumberOfBuffers", ULONG), ("FreeBuffers", ULONG), ("EventsLost", ULONG),
                ("BuffersWritten", ULONG), ("LogBuffersLost", ULONG),
                ("RealTimeBuffersLost", ULONG), ("LoggerThreadId", wintypes.HANDLE),
                ("LogFileNameOffset", ULONG), ("LoggerNameOffset", ULONG)]


class TraceProperties(ctypes.Structure):
    """EVENT_TRACE_PROPERTIES followed by room for the session name."""
    _fields_ = [("props", EVENT_TRACE_PROPERTIES), ("name", ctypes.c_wchar * 256)]


class EVENT_TRACE_HEADER(ctypes.Structure):
    _fields_ = [("Size", USHORT), ("FieldTypeFlags", USHORT), ("Version", ULONG),
                ("ThreadId", ULONG), ("ProcessId", ULONG), ("TimeStamp", ctypes.c_int64),
                ("Guid", GUID), ("ProcessorTime", ULONG64)]


class EVENT_TRACE(ctypes.Structure):
    _fields_ = [("Header", EVENT_TRACE_HEADER), ("InstanceId", ULONG),
                ("ParentInstanceId", ULONG), ("ParentGuid", GUID), ("MofData", ctypes.c_void_p),
                ("MofLength", ULONG), ("ClientContext", ULONG)]


class SYSTEMTIME(ctypes.Structure):
    _fields_ = [(n, wintypes.WORD) for n in ("wYear", "wMonth", "wDayOfWeek", "wDay",
                                             "wHour", "wMinute", "wSecond", "wMilliseconds")]


class TIME_ZONE_INFORMATION(ctypes.Structure):
    _fields_ = [("Bias", wintypes.LONG), ("StandardName", ctypes.c_wchar * 32),
                ("StandardDate", SYSTEMTIME), ("StandardBias", wintypes.LONG),
                ("DaylightName", ctypes.c_wchar * 32), ("DaylightDate", SYSTEMTIME),
                ("DaylightBias", wintypes.LONG)]


class TRACE_LOGFILE_HEADER(ctypes.Structure):
    _fields_ = [("BufferSize", ULONG), ("Version", ULONG), ("ProviderVersion", ULONG),
                ("NumberOfProcessors", ULONG), ("EndTime", ctypes.c_int64),
                ("TimerResolution", ULONG), ("MaximumFileSize", ULONG), ("LogFileMode", ULONG),
                ("BuffersWritten", ULONG), ("LogInstanceGuid", GUID),
                ("LoggerName", ctypes.c_void_p), ("LogFileName", ctypes.c_void_p),
                ("TimeZone", TIME_ZONE_INFORMATION), ("BootTime", ctypes.c_int64),
                ("PerfFreq", ctypes.c_int64), ("StartTime", ctypes.c_int64),
                ("ReservedFlags", ULONG), ("BuffersLost", ULONG)]


class EVENT_DESCRIPTOR(ctypes.Structure):
    _fields_ = [("Id", USHORT), ("Version", ctypes.c_ubyte), ("Channel", ctypes.c_ubyte),
                ("Level", ctypes.c_ubyte), ("Opcode", ctypes.c_ubyte), ("Task", USHORT),
                ("Keyword", ULONG64)]


class EVENT_HEADER(ctypes.Structure):
    _fields_ = [("Size", USHORT), ("HeaderType", USHORT), ("Flags", USHORT),
                ("EventProperty", USHORT), ("ThreadId", ULONG), ("ProcessId", ULONG),
                ("TimeStamp", ctypes.c_int64), ("ProviderId", GUID),
                ("EventDescriptor", EVENT_DESCRIPTOR), ("ProcessorTime", ULONG64),
                ("ActivityId", GUID)]


class EVENT_RECORD(ctypes.Structure):
    _fields_ = [("EventHeader", EVENT_HEADER), ("BufferContext", ULONG),
                ("ExtendedDataCount", USHORT), ("UserDataLength", USHORT),
                ("ExtendedData", ctypes.c_void_p), ("UserData", ctypes.c_void_p),
                ("UserContext", ctypes.c_void_p)]


# The callback receives the EVENT_RECORD address; fields are read at fixed
# offsets because building ctypes objects per event is too slow under load.
EVENT_RECORD_CALLBACK = (ctypes.WINFUNCTYPE if IS_WIN else ctypes.CFUNCTYPE)(None, ctypes.c_void_p)


class EVENT_FILTER_DESCRIPTOR(ctypes.Structure):
    _fields_ = [("Ptr", ULONG64), ("Size", ULONG), ("Type", ULONG)]


class ENABLE_TRACE_PARAMETERS(ctypes.Structure):
    _fields_ = [("Version", ULONG), ("EnableProperty", ULONG), ("ControlFlags", ULONG),
                ("SourceId", GUID), ("EnableFilterDesc", ctypes.POINTER(EVENT_FILTER_DESCRIPTOR)),
                ("FilterDescCount", ULONG)]


class EVENT_TRACE_LOGFILEW(ctypes.Structure):
    _fields_ = [("LogFileName", wintypes.LPWSTR), ("LoggerName", wintypes.LPWSTR),
                ("CurrentTime", ctypes.c_int64), ("BuffersRead", ULONG),
                ("ProcessTraceMode", ULONG), ("CurrentEvent", EVENT_TRACE),
                ("LogfileHeader", TRACE_LOGFILE_HEADER), ("BufferCallback", ctypes.c_void_p),
                ("BufferSize", ULONG), ("Filled", ULONG), ("EventsLost", ULONG),
                ("EventRecordCallback", EVENT_RECORD_CALLBACK), ("IsKernelTrace", ULONG),
                ("Context", ctypes.c_void_p)]


OFF_EVENT_ID = EVENT_RECORD.EventHeader.offset + EVENT_HEADER.EventDescriptor.offset + EVENT_DESCRIPTOR.Id.offset
OFF_PROVIDER = EVENT_RECORD.EventHeader.offset + EVENT_HEADER.ProviderId.offset
OFF_USER_LEN = EVENT_RECORD.UserDataLength.offset
OFF_USER_DATA = EVENT_RECORD.UserData.offset

WNODE_FLAG_TRACED_GUID = 0x00020000
EVENT_TRACE_REAL_TIME_MODE = 0x00000100
EVENT_TRACE_USE_MS_FLUSH_TIMER = 0x00000010  # FlushTimer is in ms (Windows 8+)
PROCESS_TRACE_MODE_REAL_TIME = 0x00000100
PROCESS_TRACE_MODE_EVENT_RECORD = 0x10000000
EVENT_TRACE_CONTROL_STOP = 1
EVENT_CONTROL_CODE_ENABLE_PROVIDER = 1
TRACE_LEVEL_VERBOSE = 5
ERROR_ALREADY_EXISTS = 183
INVALID_PROCESSTRACE_HANDLE = 0xFFFFFFFFFFFFFFFF

KERNEL_NETWORK_GUID = GUID.parse("7DD42A49-5329-4832-8DFD-43D979153A88")
# Microsoft-Windows-TCPIP, for port scans: event 1214 is a packet the transport
# layer dropped, such as a probe of a port nothing listens on that Windows
# Firewall discarded. Event 1002 is this machine starting a TCP connection,
# whatever becomes of it: the answers aren't probes.
TCPIP_GUID = GUID.parse("2F07E2EE-15DB-40F1-90EF-9D7BA282188A")
TCPIP_DATA1 = 0x2F07E2EE
KW_TCPIP_DROPPED = 0x0000010000000000
KW_TCPIP_CONNECT = 0x0000000400000000
TCPIP_EVENTS = (1214, 1002)
EVENT_FILTER_TYPE_EVENT_ID = 0x80000200
ENABLE_TRACE_PARAMETERS_VERSION_2 = 2
SESSION_GUID = GUID.parse("5C3E6F0B-8A41-4F0E-9B6D-2D7A1E4C9F31")


def _sockaddr(data: bytes, off: int, length: int) -> tuple[str, int]:
    """(address, port) from a SOCKADDR_IN or SOCKADDR_IN6 inside an event."""
    if length < 8 or off + length > len(data):
        return "", 0
    family = data[off] | (data[off + 1] << 8)
    port = (data[off + 2] << 8) | data[off + 3]
    if family == netwatch.AF_INET:
        return netwatch._ip(data[off + 4:off + 8], netwatch.AF_INET), port
    if family == netwatch.AF_INET6 and length >= 24:
        return netwatch._ip(data[off + 8:off + 24], netwatch.AF_INET6), port
    return "", port


def check_layouts() -> None:
    """Fail fast if this Python's struct layouts don't match the Windows SDK."""
    if not IS_WIN:
        return
    if struct.calcsize("P") != 8:
        raise SystemExit("OmniTOP needs 64-bit Python.")
    expected = {EVENT_TRACE_PROPERTIES: 120, EVENT_TRACE_LOGFILEW: 448, EVENT_RECORD: 112,
                TRACE_LOGFILE_HEADER: 280, EVENT_HEADER: 80}
    for cls, size in expected.items():
        actual = ctypes.sizeof(cls)
        if actual != size:
            raise SystemExit(f"Internal error: {cls.__name__} is {actual} bytes, expected {size}.")


def _advapi():
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.StartTraceW.argtypes = [ctypes.POINTER(ULONG64), wintypes.LPCWSTR, ctypes.c_void_p]
    adv.StartTraceW.restype = ULONG
    adv.ControlTraceW.argtypes = [ULONG64, wintypes.LPCWSTR, ctypes.c_void_p, ULONG]
    adv.ControlTraceW.restype = ULONG
    adv.EnableTraceEx2.argtypes = [ULONG64, ctypes.POINTER(GUID), ULONG, ctypes.c_ubyte,
                                   ULONG64, ULONG64, ULONG, ctypes.c_void_p]
    adv.EnableTraceEx2.restype = ULONG
    adv.OpenTraceW.argtypes = [ctypes.POINTER(EVENT_TRACE_LOGFILEW)]
    adv.OpenTraceW.restype = ULONG64
    adv.ProcessTrace.argtypes = [ctypes.POINTER(ULONG64), ULONG, ctypes.c_void_p, ctypes.c_void_p]
    adv.ProcessTrace.restype = ULONG
    adv.CloseTrace.argtypes = [ULONG64]
    adv.CloseTrace.restype = ULONG
    return adv


class EtwCapture:
    """Real-time ETW session on Microsoft-Windows-Kernel-Network."""

    # event id -> (protocol, outbound, address length). Payload layout for all
    # of these: PID u32, size u32, daddr, saddr, dport u16be, sport u16be, ...
    # saddr:sport is always this machine's end; daddr:dport is the peer.
    EVENTS = {10: (TCP, True, 4), 11: (TCP, False, 4), 26: (TCP, True, 16), 27: (TCP, False, 16),
              42: (UDP, True, 4), 43: (UDP, False, 4), 58: (UDP, True, 16), 59: (UDP, False, 16)}

    # Kernel-Network's TCP accepts (IPv4, IPv6) and TCPIP's drops, the events a
    # port scan shows up in, and the connections this machine makes.
    PROBE_EVENTS = frozenset((15, 31, 12, 28) + TCPIP_EVENTS)

    # Enough for scans alone: connections made and accepted, and UDP sent (what comes back isn't a probe).
    PROBES_ONLY = (12, 15, 28, 31, 42, 58)

    def __init__(self, acc: Accumulator, own_port: int = 0, owner_pid: int | None = None,
                 scans: netwatch.ScanWatch | None = None, session: tuple[str, GUID] | None = None,
                 events: tuple[int, ...] | None = None) -> None:
        """session: (name, GUID) of a session of its own (the agent's), and events: only these of Kernel-Network's."""
        self.acc = acc
        self.scans = scans
        self.session_name, self.session_guid = session or (SESSION_NAME, SESSION_GUID)
        self.events = events
        self.probe_log = None   # debugging: called with every probe event before filtering
        self.adv = _advapi()
        self.session: int | None = None
        self.trace: int | None = None
        self._stopping = False
        self._halt = threading.Event()
        self._callback = EVENT_RECORD_CALLBACK(self._on_event)
        self._logfile = None
        self.scans_error = ""
        self.adapter_of: dict[bytes, str] = {}   # local address -> its adapter's key, while someone looks at one
        self.watch_own = True                    # keep track of this app's own processes (DiskTrace doesn't need to)
        self.names = ProcessNames().get
        # This app's own traffic: its web server's port, and the processes it
        # runs as (this one, plus the window and its browser engine).
        self.own_port = own_port
        self._roots = {os.getpid()} | ({owner_pid} if owner_pid else set())
        self.own_pids = frozenset(self._roots)

    def _props(self) -> TraceProperties:
        tp = TraceProperties()
        p = tp.props
        p.Wnode.BufferSize = ctypes.sizeof(tp)
        p.Wnode.Flags = WNODE_FLAG_TRACED_GUID
        p.Wnode.ClientContext = 1
        p.Wnode.Guid = self.session_guid
        p.BufferSize = 64
        p.MinimumBuffers = 8
        p.MaximumBuffers = 64
        # Hand partly filled buffers over every tick; the default 1 s flush
        # would deliver light traffic in once-a-second clumps.
        p.LogFileMode = EVENT_TRACE_REAL_TIME_MODE | EVENT_TRACE_USE_MS_FLUSH_TIMER
        p.FlushTimer = round(FASTEST_TICK * 1000)
        p.LoggerNameOffset = TraceProperties.name.offset
        return tp

    def _stop_session(self) -> int:
        tp = self._props()
        return self.adv.ControlTraceW(0, self.session_name, ctypes.byref(tp), EVENT_TRACE_CONTROL_STOP)

    def start(self) -> None:
        handle = ULONG64()
        tp = self._props()
        rc = self.adv.StartTraceW(ctypes.byref(handle), self.session_name, ctypes.byref(tp))
        if rc == ERROR_ALREADY_EXISTS:  # left over from a run that didn't shut down cleanly
            stop_rc = self._stop_session()
            if stop_rc == 5:  # ERROR_ACCESS_DENIED: not elevated, so say that instead
                rc = stop_rc
            else:
                tp = self._props()
                rc = self.adv.StartTraceW(ctypes.byref(handle), self.session_name, ctypes.byref(tp))
        if rc:
            raise OSError(rc, f"Couldn't start the trace session: {ctypes.FormatError(rc).strip()}")
        self.session = handle.value
        self._enable()

        log = EVENT_TRACE_LOGFILEW()
        log.LoggerName = self.session_name
        log.ProcessTraceMode = PROCESS_TRACE_MODE_REAL_TIME | PROCESS_TRACE_MODE_EVENT_RECORD
        log.EventRecordCallback = self._callback
        self._logfile = log
        trace = self.adv.OpenTraceW(ctypes.byref(log))
        if trace == INVALID_PROCESSTRACE_HANDLE:
            err = ctypes.get_last_error()
            self.stop()
            raise OSError(err, f"Couldn't open the trace: {ctypes.FormatError(err).strip()}")
        self.trace = trace
        threading.Thread(target=self._pump, name="etw", daemon=True).start()
        if self.watch_own:
            threading.Thread(target=self._watch_own, name="own-pids", daemon=True).start()

    def _enable(self) -> None:
        """The providers of the session: Kernel-Network, and TCPIP for scans."""
        rc = 1
        if self.events:
            self._network_filter = self._event_filter(self.events)
            rc = self.adv.EnableTraceEx2(self.session, ctypes.byref(KERNEL_NETWORK_GUID),
                                         EVENT_CONTROL_CODE_ENABLE_PROVIDER, TRACE_LEVEL_VERBOSE,
                                         0xFFFFFFFFFFFFFFFF, 0, 0, ctypes.byref(self._network_filter[0]))
        if rc:   # all of them: what isn't wanted is left out in the callback
            rc = self.adv.EnableTraceEx2(self.session, ctypes.byref(KERNEL_NETWORK_GUID),
                                         EVENT_CONTROL_CODE_ENABLE_PROVIDER, TRACE_LEVEL_VERBOSE,
                                         0xFFFFFFFFFFFFFFFF, 0, 0, None)
        if rc:
            self.stop()
            raise OSError(rc, f"Couldn't enable the network provider: {ctypes.FormatError(rc).strip()}")
        if self.scans is not None:
            self._enable_tcpip()

    @staticmethod
    def _event_filter(ids) -> tuple:
        """(ENABLE_TRACE_PARAMETERS, what it points to) that let only these event IDs through."""
        raw = struct.pack(f"<BBH{len(ids)}H", 1, 0, len(ids), *ids)   # EVENT_FILTER_EVENT_ID, FilterIn
        data = ctypes.create_string_buffer(raw, len(raw))
        desc = EVENT_FILTER_DESCRIPTOR(ctypes.addressof(data), len(raw), EVENT_FILTER_TYPE_EVENT_ID)
        params = ENABLE_TRACE_PARAMETERS(Version=ENABLE_TRACE_PARAMETERS_VERSION_2,
                                         EnableFilterDesc=ctypes.pointer(desc), FilterDescCount=1)
        return params, data, desc

    def _enable_tcpip(self) -> None:
        """Add the TCPIP provider, limited to the events that tell port scans.

        Scan detection is extra: if the provider can't be added, capture carries on without it.
        """
        self._tcpip_filter = self._event_filter(TCPIP_EVENTS)
        rc = self.adv.EnableTraceEx2(self.session, ctypes.byref(TCPIP_GUID),
                                     EVENT_CONTROL_CODE_ENABLE_PROVIDER, TRACE_LEVEL_VERBOSE,
                                     KW_TCPIP_DROPPED | KW_TCPIP_CONNECT, 0, 0, ctypes.byref(self._tcpip_filter[0]))
        if rc:   # no event ID filtering here: all of both kinds, sorted out in the callback
            rc = self.adv.EnableTraceEx2(self.session, ctypes.byref(TCPIP_GUID),
                                         EVENT_CONTROL_CODE_ENABLE_PROVIDER, TRACE_LEVEL_VERBOSE,
                                         KW_TCPIP_DROPPED | KW_TCPIP_CONNECT, 0, 0, None)
        if rc:
            self.scans_error = ctypes.FormatError(rc).strip()
            print(f"Port scan detection is off: {self.scans_error}", flush=True)

    def _watch_own(self) -> None:
        """Keep the set of this app's processes current (the browser engine starts its own)."""
        while True:
            try:
                self.own_pids = process_tree(self._roots)
            except OSError:
                pass
            if self._halt.wait(2):
                return

    def _pump(self) -> None:
        handles = (ULONG64 * 1)(self.trace)
        rc = self.adv.ProcessTrace(handles, 1, None, None)
        if rc and not self._stopping:
            print(f"Trace processing stopped: {ctypes.FormatError(rc).strip()}", flush=True)

    def _on_event(self, rec: int) -> None:
        try:
            eid = ctypes.c_uint16.from_address(rec + OFF_EVENT_ID).value
            spec = self.EVENTS.get(eid)
            if spec is None:
                if eid in self.PROBE_EVENTS and self.scans is not None:
                    self._on_probe(rec, eid)
                return
            proto, outbound, alen = spec
            need = 12 + 2 * alen
            if ctypes.c_uint16.from_address(rec + OFF_USER_LEN).value < need:
                return
            data = ctypes.string_at(ctypes.c_void_p.from_address(rec + OFF_USER_DATA).value, need)
            pid, size = struct.unpack_from("<II", data, 0)
            dport, sport = struct.unpack_from(">HH", data, 8 + 2 * alen)
            # Ours: any socket of this app's processes, and both ends of the
            # loopback connections to its web server (127.0.0.1 only, IPv4).
            own = pid in self.own_pids or (alen == 4 and data[8] == 127
                                           and self.own_port in (sport, dport))
            adapter = self.adapter_of.get(data[8 + alen:8 + 2 * alen]) if self.adapter_of else None
            self.acc.add(sport, dport, size, proto, outbound, pid, own, adapter)
            if outbound and proto == UDP and self.scans is not None:
                self.scans.sending(sport)
        except Exception:  # never let an exception escape into ETW's thread
            pass

    def _on_probe(self, rec: int, eid: int) -> None:
        """Pass what may be one probe of a port scan, or tells what isn't one, to the scan watcher."""
        n = ctypes.c_uint16.from_address(rec + OFF_USER_LEN).value
        data = ctypes.string_at(ctypes.c_void_p.from_address(rec + OFF_USER_DATA).value, n)
        if eid < 1000:
            # Kernel-Network accept or connect: same layout as the data events above
            alen = 4 if eid in (12, 15) else 16
            if n < 12 + 2 * alen:
                return
            family = netwatch.AF_INET if alen == 4 else netwatch.AF_INET6
            remote, local = (netwatch._ip(data[o:o + alen], family) for o in (8, 8 + alen))
            rport, lport = struct.unpack_from(">HH", data, 8 + 2 * alen)
            if self.probe_log:
                self.probe_log(eid, 6, local, lport, remote, rport, 0)
            if eid in (12, 28):
                self.scans.connecting(remote, rport, lport)
            elif not netwatch.ignorable(remote):
                self.scans.probe(remote, lport, TCP, "open", rport, local)
            return
        if ctypes.c_uint32.from_address(rec + OFF_PROVIDER).value != TCPIP_DATA1:
            return
        # 1214: proto, family, local len, local sockaddr, remote len, remote sockaddr, reason, count
        # 1002: connection (a pointer), local len, local sockaddr, remote len, remote sockaddr, ...
        lo = 12
        llen, = struct.unpack_from("<I", data, lo - 4)
        local, lport = _sockaddr(data, lo, llen)
        rlen, = struct.unpack_from("<I", data, lo + llen)
        ro = lo + llen + 4
        remote, rport = _sockaddr(data, ro, rlen)
        if eid == 1002:
            if self.probe_log:
                self.probe_log(eid, 6, local, lport, remote, rport, 0)
            self.scans.connecting(remote, rport, lport)
            return
        proto, = struct.unpack_from("<I", data, 0)
        if self.probe_log:
            self.probe_log(eid, proto, local, lport, remote, rport, struct.unpack_from("<I", data, ro + rlen)[0])
        if proto not in (6, 17) or not lport or netwatch.ignorable(remote, local):
            return
        self.scans.probe(remote, lport, TCP if proto == 6 else UDP, "closed", rport, local)

    def stop(self) -> None:
        self._stopping = True
        self._halt.set()
        if self.session is not None:
            self._stop_session()
            self.session = None
        if self.trace is not None:
            self.adv.CloseTrace(self.trace)
            self.trace = None


class ProcessNames:
    """pid -> executable name, cached for 30 seconds."""

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    def __init__(self) -> None:
        self._cache: dict[int, tuple[str, float]] = {}
        if not IS_WIN:
            return
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._open = k32.OpenProcess
        self._open.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self._open.restype = wintypes.HANDLE
        self._query = k32.QueryFullProcessImageNameW
        self._query.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                ctypes.POINTER(wintypes.DWORD)]
        self._query.restype = wintypes.BOOL
        self._close = k32.CloseHandle
        self._close.argtypes = [wintypes.HANDLE]

    def get(self, pid: int) -> str:
        if pid == 0:
            return ""
        if pid == 4 and IS_WIN:
            return "System"
        now = time.monotonic()
        hit = self._cache.get(pid)
        if hit and now - hit[1] < 30:
            return hit[0]
        name = self._lookup(pid)
        self._cache[pid] = (name, now)
        return name

    def _lookup(self, pid: int) -> str:
        if not IS_WIN:
            return netwatch.process_name(pid)
        h = self._open(self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if self._query(h, 0, buf, ctypes.byref(size)):
                return os.path.splitext(os.path.basename(buf.value))[0]
            return ""
        finally:
            self._close(h)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_k32 = None


def _toolhelp():
    global _k32
    if _k32 is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        for f in (k.Process32FirstW, k.Process32NextW):
            f.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            f.restype = wintypes.BOOL
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        k.GetProcessTimes.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        _k32 = k
    return _k32


def _started(k, pid: int) -> int | None:
    """When a process started (FILETIME ticks), or None if it can't be opened."""
    h = k.OpenProcess(ProcessNames.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        t = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in t)):
            return None
        return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime
    finally:
        k.CloseHandle(h)


def process_tree(roots) -> frozenset[int]:
    """The given processes and everything they started that's still running."""
    k = _toolhelp()
    snap = k.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())
    children: dict[int, list[int]] = {}
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(pe)
        ok = k.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            children.setdefault(pe.th32ParentProcessID, []).append(pe.th32ProcessID)
            ok = k.Process32NextW(snap, ctypes.byref(pe))
    finally:
        k.CloseHandle(snap)
    started = {}
    for pid in roots:
        t = _started(k, pid)
        if t is not None:
            started[pid] = t
    todo = list(started)
    while todo:
        parent = todo.pop()
        for child in children.get(parent, ()):
            if child in started:
                continue
            t = _started(k, child)
            # Windows reuses process IDs, so a process that's older than its
            # "parent" was really started by an earlier holder of that ID.
            if t is not None and t >= started[parent]:
                started[child] = t
                todo.append(child)
    return frozenset(started)


# ---------------------------------------------------------------------------
# Demo traffic
# ---------------------------------------------------------------------------

class Demo:
    """Simulated traffic so the view can be tried without elevation."""

    if IS_WIN:
        PROCS = {1101: "chrome", 1102: "msedge", 1103: "Spotify", 1104: "OneDrive", 1105: "svchost",
                 1106: "ms-teams", 1107: "Code", 1108: "steam", 1109: "postgres", 4: "System",
                 1111: "OUTLOOK", 1112: "ssh", 1113: "TermService", 1114: "telnet"}
    else:
        PROCS = {1101: "Safari", 1102: "Google Chrome", 1103: "Spotify", 1104: "Dropbox",
                 1105: "mdnsresponder", 1106: "FaceTime", 1107: "Code", 1108: "steam",
                 1109: "postgres", 4: "kernel_task", 1111: "Mail", 1112: "ssh",
                 1113: "screensharingd", 1114: "telnet"}
    TELNET_PEER = "192.168.1.40"               # the demo's telnet server, for TelnetWatch's peers

    # remote port, protocol, inbound bytes/s, outbound bytes/s, pid, weight
    PROFILES = [
        (443, TCP, 2.5e5, 1.5e4, 1101, 10), (443, TCP, 1.2e5, 1e4, 1102, 4),
        (443, TCP, 4e4, 3e3, 1103, 2), (443, TCP, 2e4, 3e5, 1104, 2),
        (80, TCP, 6e4, 3e3, 1101, 2), (53, UDP, 600, 300, 1105, 6), (123, UDP, 90, 90, 1105, 1),
        (5353, UDP, 400, 400, 1101, 2), (1900, UDP, 300, 200, 1105, 1),
        (3478, UDP, 2e5, 1.8e5, 1106, 1), (22, TCP, 3e3, 1e3, 1112, 1),
        (993, TCP, 2e3, 500, 1111, 1), (5432, TCP, 5e4, 1e4, 1107, 1),
        (8080, TCP, 8e4, 4e3, 1107, 1), (27015, UDP, 4e4, 1.5e4, 1108, 1),
        (5228, TCP, 200, 100, 1101, 1), (445, TCP, 1e5, 2e4, 4, 1),
    ]
    SAME_PORT = {5353, 1900, 137, 138}

    def __init__(self, acc: Accumulator, adapters=(("e", 6), ("w", 2), ("v", 1))) -> None:
        self.acc = acc
        self.adapters = adapters                   # (key, weight): demo adapters the connections go through
        self.rng = random.Random()
        self.conns: list[dict] = []
        self._stop = threading.Event()
        self.names = lambda pid: self.PROCS.get(pid, "")

    def start(self) -> None:
        threading.Thread(target=self._run, name="demo", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _ephemeral(self) -> int:
        return self.rng.randint(49152, 65535)

    def _spawn(self) -> None:
        rng = self.rng
        weights = [p[5] for p in self.PROFILES]
        rport, proto, rin, rout, pid, _ = rng.choices(self.PROFILES, weights)[0]
        scale = rng.lognormvariate(0, 0.8)
        lport = rport if rport in self.SAME_PORT else self._ephemeral()
        self.conns.append(dict(l=lport, r=rport, proto=proto, rin=rin * scale, rout=rout * scale,
                               pid=pid, ttl=rng.uniform(3, 45), a=self._adapter()))

    def _adapter(self) -> str:
        return self.rng.choices([a for a, _ in self.adapters], [w for _, w in self.adapters])[0]

    def _run(self) -> None:
        rng = self.rng
        # Long-lived inbound sessions: this machine is the server on 3389.
        self.conns.append(dict(l=3389, r=rng.randint(50000, 60000), proto=TCP, rin=2e4,
                               rout=1.5e5, pid=1113, ttl=1e9, a=self.adapters[0][0]))
        target = 30
        last = time.perf_counter()
        telnet_at = last + 25                      # a telnet session soon after it starts, then now and then
        while not self._stop.wait(FASTEST_TICK / 2):
            now = time.perf_counter()
            dt, last = now - last, now
            if now >= telnet_at:
                telnet_at = now + rng.uniform(240, 420)
                self.conns.append(dict(l=self._ephemeral(), r=23, proto=TCP, rin=900, rout=150, pid=1114,
                                       ttl=rng.uniform(15, 25), a=self.adapters[0][0]))
            if rng.random() < dt / 8:
                target = rng.randint(20, 45)
            while len(self.conns) < target:
                self._spawn()
            if rng.random() < dt / 25:  # occasional big download
                self.conns.append(dict(l=self._ephemeral(), r=443, proto=TCP,
                                       rin=rng.uniform(1e7, 3.5e7), rout=2e5,
                                       pid=rng.choice([1108, 1104, 1101]), ttl=rng.uniform(6, 14), a=self._adapter()))
            for c in list(self.conns):
                c["ttl"] -= dt
                if c["ttl"] <= 0:
                    self.conns.remove(c)
                    continue
                f = rng.uniform(0.3, 1.7)
                b_in, b_out = int(c["rin"] * dt * f), int(c["rout"] * dt * f)
                if b_in:
                    self.acc.add(c["l"], c["r"], b_in, c["proto"], False, c["pid"], adapter=c["a"])
                if b_out:
                    self.acc.add(c["l"], c["r"], b_out, c["proto"], True, c["pid"], adapter=c["a"])


# ---------------------------------------------------------------------------
# Streaming and HTTP
# ---------------------------------------------------------------------------

class Hub:
    """Fans each tick out to every connected browser."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: set[queue.Queue] = set()
        self.last_change = time.monotonic()  # when a viewer last connected or left

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=400)  # seconds of ticks and samples, and memory from many machines
        with self._lock:
            self._subs.add(q)
            self.last_change = time.monotonic()
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subs.discard(q)
            self.last_change = time.monotonic()

    def viewers(self) -> int:
        with self._lock:
            return len(self._subs)

    def publish(self, msg: str, event: str | None = None) -> None:
        """Send msg to every viewer, as a named server-sent event if event is given."""
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait((event, msg))
            except queue.Full:  # slow client; it'll catch up on the next tick
                pass


class TickRate:
    """How often counts go out to the view. The view can change it while running."""

    def __init__(self, hz: int = DEFAULT_RATE) -> None:
        self.hz = hz
        self.wake = threading.Event()  # set when the rate changes or the ticker should stop

    @property
    def seconds(self) -> float:
        return 1 / self.hz

    def set(self, hz: int) -> None:
        if hz not in RATES:
            raise ValueError(f"rate must be one of {RATES}")
        if hz != self.hz:
            self.hz = hz
            self.wake.set()


def run_ticker(acc: Accumulator, hub: Hub, names, stop: threading.Event, rate: TickRate,
               seen: netwatch.PortSeen | None = None, view=lambda: None, telnet=None) -> None:
    """view() says which adapter's traffic to send: None for all of them. telnet, a TelnetWatch, is
    told of every adapter's traffic on port 23, this app's own included."""
    last = time.perf_counter()
    next_t = last + rate.seconds
    report_t, report = last, [0, 0, 0, 0.0]
    while not stop.is_set():
        delay = next_t - time.perf_counter()
        if delay > 0 and rate.wake.wait(delay):
            rate.wake.clear()  # new rate (or stopping): time the next tick from the last one
            next_t = last + rate.seconds
            continue
        now = time.perf_counter()
        dt, last = now - last, now
        next_t = max(next_t + rate.seconds, now)
        views = acc.drain_views()
        ports, own, (b_in, b_out, own_in, own_out, events) = views.get(view(), views[None])
        if seen is not None:
            seen.note(views[None][0], time.monotonic())   # bubbles know of every adapter's
        if telnet is not None:
            for every in views[None][:2]:
                e = every.get(netwatch.TELNET)
                if e:                                     # this machine's end, the other end's
                    telnet.traffic(e[0] + e[2], e[1] + e[3], names(e[4]))
            telnet.beat()
        rows = [[p, e[0], e[1], e[2], e[3], names(e[4])] for p, e in ports.items()]
        own_rows = [[p, e[0], e[1], e[2], e[3]] for p, e in own.items()]
        hub.publish(json.dumps({"dt": round(dt, 4), "t": rate.seconds, "in": b_in, "out": b_out,
                                "si": own_in, "so": own_out, "p": rows, "s": own_rows},
                               separators=(",", ":")))
        report[0] += events
        report[1] += b_in
        report[2] += b_out
        report[3] += dt
        if now - report_t >= 10:
            span = report[3] or 1
            print(f"{time.strftime('%H:%M:%S')}  {report[0] / span:,.0f} events/s   "
                  f"in {fmt_bits(report[1] * 8 / span)}   out {fmt_bits(report[2] * 8 / span)}   "
                  f"{len(ports)} ports this tick", flush=True)
            report_t, report = now, [0, 0, 0, 0.0]


def fmt_bits(bps: float) -> str:
    for unit, div in (("Gb/s", 1e9), ("Mb/s", 1e6), ("kb/s", 1e3)):
        if bps >= div:
            return f"{bps / div:.1f} {unit}"
    return f"{bps:.0f} b/s"


STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/index.html": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/disk.js": ("disk.js", "text/javascript; charset=utf-8"),
          "/dimm.js": ("dimm.js", "text/javascript; charset=utf-8"),
          "/memory.js": ("memory.js", "text/javascript; charset=utf-8"),
          "/gpu.js": ("gpu.js", "text/javascript; charset=utf-8"),
          "/perf.js": ("perf.js", "text/javascript; charset=utf-8"),
          "/remote.js": ("remote.js", "text/javascript; charset=utf-8"),
          "/shell.js": ("shell.js", "text/javascript; charset=utf-8"),
          "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
          "/views.js": ("views.js", "text/javascript; charset=utf-8"),
          "/watch.js": ("watch.js", "text/javascript; charset=utf-8"),
          "/zoom.js": ("zoom.js", "text/javascript; charset=utf-8"),
          "/intro.css": ("intro.css", "text/css; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8")}


class CountingWriter:
    """Passes writes through to a connection and reports how many bytes went out."""

    def __init__(self, raw, count) -> None:
        self._raw, self._count = raw, count

    def write(self, b) -> int:
        n = self._raw.write(b)
        self._count(len(b))
        return n

    def __getattr__(self, name):
        return getattr(self._raw, name)


def make_handler(hub: Hub, info: dict, port: int, rate: TickRate, on_write=None, perf=None,
                 details=None, scans=None, system=None, settings=None, discovery=None, ports_view=None,
                 telnet=None):
    """on_write(bytes, client_port) is called for everything sent, when no capture sees it.

    details(port) describes the processes on a port (GET /api/port?p=N); scans
    lists the port scans seen recently (GET /api/scans); settings holds the
    remote machines (GET and POST /api/machines); discovery finds agents on the
    local networks (GET and POST /api/found); ports_view(key or None) says which of
    this PC's adapters the Ports page shows (POST /api/ports); telnet lists the telnet
    sessions seen recently (GET /api/telnet).
    """
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}
    pusher = pushinstall.Pusher(LINUX_AGENT, os.path.join(app_settings.APP_DIR, "known_hosts"))

    class Handler(BaseHTTPRequestHandler):
        server_version = f"omniTop/{VERSION}"

        def log_message(self, fmt, *args):  # keep the console for status lines
            pass

        def setup(self):
            super().setup()
            if on_write:
                client_port = self.client_address[1]
                self.wfile = CountingWriter(self.wfile, lambda n: on_write(n, client_port))

        def _ours(self) -> bool:
            # Only answer to our own origin, so other web pages can't read this
            # machine's traffic through DNS rebinding.
            if self.headers.get("Host") in allowed_hosts:
                return True
            self.send_error(403)
            return False

        def do_GET(self):
            if not self._ours():
                return
            path = self.path.split("?", 1)[0]
            if path == "/events":
                self._events()
            elif path == "/api/port" and details is not None:
                # ?p=N for this PC, and &machine=<id> for a remote one: its agent is asked.
                query = parse_qs(urlsplit(self.path).query)
                try:
                    p = int(query.get("p", ["0"])[0])
                    if not 1 <= p <= 65535:
                        raise ValueError(p)
                except ValueError:
                    self.send_error(400)
                    return
                mid = query.get("machine", ["local"])[0]
                try:
                    d = details(p) if mid == "local" or perf is None else perf.remote_port(mid, p)
                    body = json.dumps(d, separators=(",", ":")).encode()
                except KeyError:
                    self.send_error(404)
                    return
                except perfmon.AgentError as exc:
                    self._send(503, "application/json", json.dumps({"error": str(exc)}).encode())
                    return
                except Exception:
                    traceback.print_exc()
                    self.send_error(500)
                    return
                self._send(200, "application/json", body)
            elif path == "/api/scans" and scans is not None:
                # This PC's scans, and remote machines', which say which ("m").
                found = scans.views() + (perf.remote_scans.views() if perf is not None else [])
                body = json.dumps({"scans": found, "now": round(time.time(), 1)},
                                  separators=(",", ":")).encode()
                self._send(200, "application/json", body)
            elif path == "/api/telnet" and telnet is not None:
                # This PC's telnet sessions, and remote machines', which say which ("m").
                found = telnet.views() + (perf.remote_scans.telnet_views() if perf is not None else [])
                body = json.dumps({"telnet": found, "now": round(time.time(), 1)}, separators=(",", ":")).encode()
                self._send(200, "application/json", body)
            elif path == "/api/machines" and settings is not None:
                body = json.dumps({"machines": settings.list(), "problem": settings.problem}).encode()
                self._send(200, "application/json", body)
            elif path == "/api/found" and discovery is not None:
                self._send(200, "application/json", json.dumps(discovery.view(), separators=(",", ":")).encode())
            elif path == "/api/rmem" and perf is not None:
                self._send(200, "application/json", json.dumps(perf.memory_now(), separators=(",", ":")).encode())
            elif path == "/omnitop-agent.py":
                try:
                    with open(LINUX_AGENT, "rb") as f:
                        self._send(200, "text/x-python", f.read(), download="omnitop-agent.py")
                except OSError:
                    self.send_error(404)
            elif path == "/api/info":
                body = json.dumps({**info, "tick": rate.seconds}).encode()
                self._send(200, "application/json", body)
            elif path in STATIC:
                name, ctype = STATIC[path]
                try:
                    with open(os.path.join(WEB_DIR, name), "rb") as f:
                        self._send(200, ctype, f.read())
                except OSError:
                    self.send_error(404)
            else:
                self.send_error(404)

        def do_POST(self):
            # POST /api/rate {"hz": 5} sets how many samples a second are sent.
            # Requiring a JSON body and our own Origin keeps other web pages
            # from changing it: they can't send JSON here without a CORS
            # preflight, which this server doesn't answer.
            # POST /api/perf {"interval": 250} or {"source": "utility"} does the
            # same for the CPU, disk & network tab, and POST /api/sys
            # {"interval": 250} and/or {"address": n or null} (a physical
            # address to look up) for the Memory tab. POST /api/view
            # {"machine": id or null, "numbers": bool, "page": name} says which remote
            # machine is being looked at closely, on which page, and whether the
            # others are only numbers; and
            # POST /api/machines changes the list of them, and POST /api/found
            # {"action": "look" | "on" | "ignore", ...} the looking for agents.
            # POST /api/ports {"machine": id, "adapter": key or null}: the adapter a
            # machine's Ports page shows, or all of them. POST /api/procio {"machine": id or
            # null}: whose processes' disk I/O to send (a Disk page shows a measure by process).
            if not self._ours():
                return
            path = self.path.split("?", 1)[0]
            if (path not in ("/api/rate", "/api/perf", "/api/sys", "/api/view", "/api/machines", "/api/found", "/api/ports",
                             "/api/procio")
                    or (path in ("/api/perf", "/api/view") and perf is None)
                    or (path == "/api/sys" and system is None)
                    or (path == "/api/found" and discovery is None)
                    or (path == "/api/machines" and (perf is None or settings is None))):
                self.send_error(404)
                return
            origin = self.headers.get("Origin")
            ctype = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if (origin is not None and origin not in allowed_origins) or ctype != "application/json":
                self.send_error(403)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= (2048 if path == "/api/machines" else 256):
                    raise ValueError("bad length")
                body = json.loads(self.rfile.read(length))
                if path == "/api/rate":
                    rate.set(int(body["hz"]))
                    reply = {"tick": rate.seconds}
                elif path == "/api/sys":
                    if not isinstance(body, dict) or not ({"interval", "address"} & body.keys()):
                        raise ValueError("nothing to set")
                    if "interval" in body:
                        system.set(int(body["interval"]))
                    if "address" in body:
                        system.set_address(body["address"])
                    reply = {"interval": system.interval, "address": system.address}
                elif path == "/api/view":
                    perf.set_focus(None if body["machine"] is None else str(body["machine"]),
                                   bool(body["numbers"]) if "numbers" in body else None,
                                   str(body["page"])[:16] if body.get("page") else None)
                    reply = {"machine": perf.focus, "numbers": perf.numbers, "page": perf.page}
                elif path == "/api/machines":
                    reply = self._machines(body)
                elif path == "/api/procio":
                    if perf is None:
                        raise ValueError("no perf")
                    perf.set_procio(None if body.get("machine") is None else str(body["machine"])[:16])
                    reply = {"machine": body.get("machine")}
                elif path == "/api/ports":
                    adapter = None if body.get("adapter") is None else str(body["adapter"])[:64]
                    mid = str(body.get("machine") or "local")
                    if mid == "local":
                        if ports_view is not None:
                            ports_view(adapter)
                    elif perf is not None:
                        perf.set_ports_net(mid, adapter)
                    reply = {"machine": mid, "adapter": adapter}
                elif path == "/api/found":
                    action = body["action"]
                    if action == "look":
                        discovery.look_now()
                    elif action == "on":
                        discovery.set_on(bool(body["on"]))
                    elif action == "ignore":
                        discovery.ignore(str(body["address"])[:46], int(body["port"]))
                    else:
                        raise ValueError(action)
                    reply = discovery.view()
                else:
                    if not isinstance(body, dict) or not ({"interval", "source"} & body.keys()):
                        raise ValueError("nothing to set")
                    perf.set(interval=int(body["interval"]) if "interval" in body else None,
                             source=str(body["source"]) if "source" in body else None)
                    reply = {"interval": perf.interval, "source": perf.source}
            except (ValueError, KeyError, TypeError):
                self.send_error(400)
                return
            self._send(200, "application/json", json.dumps(reply).encode())

        def _machines(self, body: dict) -> dict:
            """Add, change, move, remove or test a remote machine, or install its agent over SSH ("push", with
            "user" and "password", answers {"job"}; "pushed" {"job"} says how it's going). {"error", "field"}
            says what's wrong with a form."""
            action = body["action"]
            try:
                if action == "push":
                    m = app_settings.clean(body)
                    if m["os"] not in ("linux", "macos"):
                        raise app_settings.Invalid("os", "OmniTOP installs the agent itself on Linux and macOS.")
                    pusher.demo = perf.mode == "demo"
                    return pusher.start(m["address"], m["port"], body.get("user"), body.get("password"), m["os"])
                if action == "pushed":
                    return pusher.state(int(body["job"]))
                if action == "test":
                    m = app_settings.clean(body)
                    if perf.mode == "demo":
                        return {"ok": True, "host": m["name"] or m["address"], "os": m["os"] or "linux",
                                "system": "Simulated machine", "cpus": "8", "agent": VERSION, "memory": True}
                    return perfmon.test_agent(m["address"], m["port"])
                if action == "add":
                    reply = {"machine": settings.add(body)}
                elif action == "update":
                    reply = {"machine": settings.update(str(body["id"]), body)}
                elif action == "move":
                    settings.move(str(body["id"]), int(body["by"]))
                    reply = {}
                elif action == "remove":
                    settings.remove(str(body["id"]))
                    reply = {}
                else:
                    raise ValueError(action)
            except app_settings.Invalid as exc:
                return {"error": exc.args[1], "field": exc.args[0]}
            perf.apply_settings()
            if discovery is not None:
                discovery.publish()                        # what's watched now isn't offered
            return {**reply, "machines": settings.list()}

        def _send(self, code: int, ctype: str, body: bytes, download: str = "") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{download}"')
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _events(self) -> None:
            q = hub.subscribe()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(b"retry: 2000\n\n")
                self.wfile.flush()
                while True:
                    try:
                        event, msg = q.get(timeout=15)
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                    else:
                        head = b"event: " + event.encode() + b"\n" if event else b""
                        self.wfile.write(head + b"data: " + msg.encode() + b"\n\n")
                    self.wfile.flush()
            except OSError:  # browser went away
                pass
            finally:
                hub.unsubscribe(q)

    return Handler


# ---------------------------------------------------------------------------
# Service names
# ---------------------------------------------------------------------------

EXTRA_SERVICES = {1194: "openvpn", 1900: "ssdp", 3306: "mysql", 3478: "stun", 5228: "gcm",
                  5353: "mdns", 5355: "llmnr", 5432: "postgresql", 6379: "redis",
                  7680: "delivery-opt", 8080: "http-alt", 8443: "https-alt", 9092: "kafka",
                  9200: "elasticsearch", 27015: "steam", 27017: "mongodb", 51820: "wireguard"}
OVERRIDES = {53: "dns", 3389: "rdp", 445: "smb"}


def load_services() -> dict[int, str]:
    if IS_WIN:
        path = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32",
                            "drivers", "etc", "services")
    else:
        path = "/etc/services"   # macOS ships the same IANA-style list
    out: dict[int, str] = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split("#", 1)[0].split()
                if len(parts) >= 2 and "/" in parts[1]:
                    num = parts[1].split("/", 1)[0]
                    if num.isdigit():
                        out.setdefault(int(num), parts[0])
    except OSError:
        pass
    for p, name in EXTRA_SERVICES.items():
        out.setdefault(p, name)
    out.update(OVERRIDES)
    return out


WINDOWS_DYNAMIC = (49152, 65535)   # Windows' and macOS's ephemeral range, if the real one can't be read


def _sysctl_int(name: str, default: int) -> int:
    """Read one integer sysctl by name (macOS), or return the default."""
    libc = ctypes.CDLL(None, use_errno=True)
    val = ctypes.c_uint32()
    size = ctypes.c_size_t(ctypes.sizeof(val))
    if libc.sysctlbyname(name.encode(), ctypes.byref(val), ctypes.byref(size), None, 0):
        return default
    return val.value


def dynamic_ports() -> dict:
    """This PC's ephemeral (dynamic) TCP port range: {"start", "end", "read"}.

    The OS hands these ports out to outgoing connections. The range can be
    changed, so it's read rather than assumed: netsh on Windows (whose labels
    are translated, so only its two numbers are used: the first port, then
    how many), sysctl on macOS.
    """
    if not IS_WIN:
        start = _sysctl_int("net.inet.ip.portrange.first", WINDOWS_DYNAMIC[0])
        end = _sysctl_int("net.inet.ip.portrange.last", WINDOWS_DYNAMIC[1])
        if 1 <= start <= end <= 65535:
            return {"start": start, "end": end, "read": True}
        return {"start": WINDOWS_DYNAMIC[0], "end": WINDOWS_DYNAMIC[1], "read": False}
    try:
        out = subprocess.run(["netsh", "interface", "ipv4", "show", "dynamicport", "tcp"],
                             capture_output=True, text=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        nums = [int(n) for n in re.findall(r"\d+", out)]
        if len(nums) >= 2:
            start, count = nums[-2], nums[-1]
            if 1 <= start <= 65535 and 1 <= count and start + count - 1 <= 65535:
                return {"start": start, "end": start + count - 1, "read": True}
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return {"start": WINDOWS_DYNAMIC[0], "end": WINDOWS_DYNAMIC[1], "read": False}


# ---------------------------------------------------------------------------
# Startup
# ---------------------------------------------------------------------------

def is_admin() -> bool:
    if IS_WIN:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except OSError:
            return False
    return os.geteuid() == 0


def free_port(start: int) -> int:
    for p in range(start, start + 50):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise SystemExit(f"No free port found between {start} and {start + 49}.")


def wait_for_server(url: str, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urlopen(url + "api/info", timeout=1):
                return True
        except OSError:
            time.sleep(0.5)
    return False


def relaunch_elevated(args) -> int:
    """Start an elevated copy of this server, then open the browser from here.

    The copy runs from %LOCALAPPDATA% because elevated processes can't always
    see drive letters mounted in the user's session (Google Drive, mapped
    network drives). The browser is opened from this unelevated process so it
    doesn't run as administrator.
    """
    port = free_port(args.port)
    if not IS_WIN:
        # macOS: osascript shows the administrator prompt and runs the server
        # as root from the app data folder — elevated processes can't always
        # read the user's Documents folder — with its output in a log so
        # start-up errors can be read afterwards. nohup can't be used: in the
        # root context the prompt's helper runs in, its detach-from-console
        # call fails.
        os.makedirs(app_settings.APP_DIR, exist_ok=True)
        here = os.path.dirname(os.path.abspath(__file__))
        for name in ("server.py", "settings.py", "sysmon.py", "perfmon.py", "gpumon.py",
                     "netwatch.py", "pcapcap.py", "latency.py", "discover.py", "pushinstall.py"):
            shutil.copyfile(os.path.join(here, name), os.path.join(app_settings.APP_DIR, name))
        shutil.copytree(WEB_DIR, os.path.join(app_settings.APP_DIR, "web"), dirs_exist_ok=True)
        os.makedirs(os.path.join(app_settings.APP_DIR, "linux"), exist_ok=True)
        shutil.copyfile(LINUX_AGENT, os.path.join(app_settings.APP_DIR, "linux", "omnitop-agent.py"))
        script = os.path.join(app_settings.APP_DIR, "server.py")
        cmd = f"trap '' HUP; exec '{sys.executable}' '{script}' --port {port} --elevated </dev/null"
        log = "/tmp/omniTop-elevated.log"
        rc = subprocess.run(["osascript", "-e",
                             f'do shell script "{cmd} >> {log} 2>&1 &" with administrator privileges'],
                            capture_output=True, text=True)
        if rc.returncode:
            print("Live capture needs administrator rights, and elevation was cancelled or failed.")
            print("To try the view with simulated traffic instead:  python server.py --demo")
            return 1
        url = f"http://127.0.0.1:{port}/"
        print(f"Started the capture server as administrator. Waiting for {url} ...")
        if not wait_for_server(url, 90):
            print(f"The capture server didn't respond. Its output is in {log}.")
            return 1
        print(f"Running. Open {url} (stop it with:  sudo pkill -f 'server.py --port {port} --elevated').")
        if not args.no_browser:
            webbrowser.open(url)
        return 0
    dest = os.path.join(os.environ.get("LOCALAPPDATA") or HERE, "PortTrafficViz")
    os.makedirs(dest, exist_ok=True)
    shutil.copy2(os.path.abspath(__file__), os.path.join(dest, "server.py"))
    for module in ("sysmon.py", "perfmon.py", "gpumon.py", "netwatch.py"):
        shutil.copy2(os.path.join(HERE, module), os.path.join(dest, module))
    shutil.copytree(WEB_DIR, os.path.join(dest, "web"), dirs_exist_ok=True)
    os.makedirs(os.path.join(dest, "linux"), exist_ok=True)
    shutil.copy2(LINUX_AGENT, os.path.join(dest, "linux", "omnitop-agent.py"))

    shell32 = ctypes.WinDLL("shell32")
    shell32.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                      wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    params = f'"{os.path.join(dest, "server.py")}" --port {port} --elevated'
    rc = shell32.ShellExecuteW(None, "runas", sys.executable, params, dest, 1) or 0
    if rc <= 32:
        print("Live capture needs administrator rights, and elevation was cancelled or failed.")
        print("To try the view with simulated traffic instead:  python server.py --demo")
        return 1

    url = f"http://127.0.0.1:{port}/"
    print(f"Started the capture server in a new administrator window.\nWaiting for {url} ...")
    if not wait_for_server(url, 90):
        print("The capture server didn't respond. Check the administrator window for an error.")
        return 1
    print(f"Running. Open {url} (close the administrator window to stop).")
    if not args.no_browser:
        webbrowser.open(url)
    return 0


def install_close_handler(cleanup) -> None:
    """Stop the ETW session when the console window is closed, not just on Ctrl+C."""
    if not IS_WIN:
        return
    handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

    def handler(_ctrl_type):
        cleanup()
        return False  # let Python's own handling (KeyboardInterrupt) run too

    install_close_handler._ref = handler_type(handler)  # keep the callback alive
    ctypes.windll.kernel32.SetConsoleCtrlHandler(install_close_handler._ref, True)


class Server:
    """A traffic source (live ETW or demo) plus the local web server streaming it.

    Used by serve() below and by the desktop app (desktop.py).
    """

    def __init__(self, mode: str, port: int, exact_port: bool = False,
                 owner_pid: int | None = None, settings_path: str | None = None) -> None:
        """owner_pid: the window's process, when capture runs in a separate helper.

        settings_path: the window's settings file, as the helper may run as another user.
        """
        self.mode = mode
        if mode == "demo":
            self.settings = app_settings.Settings(None, perfmon.DEMO_MACHINES)
        else:
            self.settings = app_settings.Settings(settings_path or app_settings.PATH)
        self.port = port if exact_port else free_port(port)
        self.acc = Accumulator()
        self.hub = Hub()
        self.rate = TickRate()
        # Which processes use each port (for the pinned-port bubbles), and port scans
        self.seen = netwatch.PortSeen()
        self.scans = netwatch.ScanWatch(self.hub, live=mode != "demo")
        self.telnet = netwatch.TelnetWatch(self.hub, peers=(lambda: [(Demo.TELNET_PEER, "client")]) if mode == "demo"
                                           else netwatch.telnet_peers)
        self.scans.telnet = self.telnet
        self.demo_scans = None
        if mode == "demo":
            self.source = Demo(self.acc)
            self.details = netwatch.DemoDetails(self.source, self.seen)
            self.demo_scans = netwatch.DemoScans(self.scans)
            on_write = self._count_own_stream  # nothing captures the real stream in demo mode
        else:
            if IS_WIN:
                self.source = EtwCapture(self.acc, own_port=self.port,
                                         owner_pid=owner_pid, scans=self.scans)
            else:
                import pcapcap
                self.source = pcapcap.PcapCapture(self.acc, own_port=self.port,
                                                  owner_pid=owner_pid, scans=self.scans)
            self.details = netwatch.PortDetails(self.seen)
            on_write = None
        self.source.start()
        self.scans.start()
        if self.demo_scans:
            self.demo_scans.start()
        self.done = threading.Event()
        self.ports_view: str | None = None          # the adapter the Ports page shows (its LUID), or None
        # CPU, disk & network tab (CPU Graph's sampler), at its own rate
        self.perf = perfmon.PerfMonitor(self.hub, mode, self.settings)
        # Agents on the local networks, to offer on the Remote tab
        self.discovery = discover.Discovery(self.perf, self.settings, self.hub, demo=mode == "demo")
        # Memory, GPU and CPU for the Memory page, at its own rate
        self.sysmon = sysmon.SystemMonitor(self.hub, mode, ProcessNames().get)
        try:
            info = {"mode": mode, "rates": list(RATES), "host": socket.gethostname(),
                    "version": VERSION, "agent": linux_agent_version(),
                    "platform": "macos" if IS_MAC else ("win" if IS_WIN else sys.platform),
                    "services": load_services(), "dynamic": dynamic_ports()}
            self.httpd = ThreadingHTTPServer(
                ("127.0.0.1", self.port),
                make_handler(self.hub, info, self.port, self.rate, on_write, self.perf,
                             self.details, self.scans, self.sysmon, self.settings, self.discovery,
                             self.set_ports_view, self.telnet))
        except BaseException:
            self.source.stop()
            self.scans.stop()
            if self.demo_scans:
                self.demo_scans.stop()
            raise
        self.perf.start()
        self.discovery.start()
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.port}/"
        threading.Thread(target=run_ticker,
                         args=(self.acc, self.hub, self.source.names, self.done, self.rate, self.seen,
                               lambda: self.ports_view, self.telnet),
                         name="ticker", daemon=True).start()
        self.sysmon.start()

    def set_ports_view(self, key: str | None) -> None:
        """The Ports page shows only this adapter's traffic (its key), or every adapter's."""
        self.ports_view = key
        self.acc.watch([key])
        if key and not getattr(self, "_mapping", False) and isinstance(self.source, EtwCapture):
            self._mapping = True
            threading.Thread(target=self._map_adapters, name="adapters", daemon=True).start()

    def _map_adapters(self) -> None:
        """While an adapter is looked at: which local address is whose, now and then (addresses change)."""
        while not self.done.is_set():
            if self.ports_view:
                try:
                    self.source.adapter_of = latency.address_keys()
                except OSError:
                    pass
            else:
                self.source.adapter_of = {}
            self.done.wait(5)

    def _count_own_stream(self, size: int, client_port: int) -> None:
        # What a capture would see: this server's socket sending, the window's receiving.
        pid = os.getpid()
        self.acc.add(self.port, client_port, size, TCP, True, pid, own=True)
        self.acc.add(client_port, self.port, size, TCP, False, pid, own=True)

    def stop_capture(self) -> None:
        if not self.done.is_set():
            self.done.set()
            self.rate.wake.set()
            self.source.stop()
            self.scans.stop()
            if self.demo_scans:
                self.demo_scans.stop()
            self.sysmon.stop()
            self.perf.stop()
            self.discovery.stop()

    def run(self) -> None:
        """Serve until shutdown() is called from another thread (or Ctrl+C)."""
        try:
            self.httpd.serve_forever(poll_interval=0.5)
        finally:
            self.stop_capture()
            self.httpd.server_close()

    def shutdown(self) -> None:
        self.stop_capture()
        self.httpd.shutdown()


def serve(args, mode: str) -> int:
    if not IS_WIN:
        # A shell that starts this server in the background (osascript's
        # "do shell script" when elevating) can leave SIGTERM ignored or
        # blocked, so the printed kill command wouldn't stop the server.
        # A real handler plus an explicit unblock covers both.
        def _on_term(_sig, _frame):
            os._exit(0)

        def _arm_term():
            signal.signal(signal.SIGTERM, _on_term)
            signal.pthread_sigmask(signal.SIG_UNBLOCK, [signal.SIGTERM])

        _arm_term()
    srv = Server(mode, args.port, exact_port=args.elevated)
    install_close_handler(srv.stop_capture)
    if not IS_WIN:
        _arm_term()  # re-arm in case anything during setup changed it
    install_close_handler(srv.stop_capture)
    label = "simulated traffic" if mode == "demo" else "live capture of this machine's TCP and UDP traffic"
    print(f"OmniTOP: {label}\nServing {srv.url}  (Ctrl+C or close this window to stop)", flush=True)
    if not args.no_browser and not args.elevated:
        threading.Timer(0.3, webbrowser.open, (srv.url,)).start()
    try:
        srv.run()
    except KeyboardInterrupt:
        pass
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Live isometric view of per-port network traffic.")
    ap.add_argument("--demo", action="store_true", help="simulate traffic instead of capturing it")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="local web port (default 8787)")
    ap.add_argument("--no-browser", action="store_true", help="don't open a browser window")
    ap.add_argument("--elevated", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    check_layouts()
    if args.demo:
        return serve(args, "demo")
    if not is_admin():
        return relaunch_elevated(args)
    return serve(args, "live")


if __name__ == "__main__":
    elevated = "--elevated" in sys.argv
    try:
        code = main()
    except SystemExit as stop:
        if isinstance(stop.code, str):
            print(stop.code)
            code = 1
        else:
            code = stop.code or 0
    except BaseException:
        traceback.print_exc()
        code = 1
    if elevated and code:
        # This window was opened for us; keep it up so the error can be read.
        input("\nPress Enter to close this window.")
    sys.exit(code)
