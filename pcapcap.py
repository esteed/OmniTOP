"""macOS packet capture with libpcap: the ETW replacement.

Windows builds the port feed from ETW, which reports every send and receive
with the process behind it. macOS has no ETW; this module reads the packets
off the wire with libpcap (BPF underneath, needs administrator rights like
ETW does) and works out the process behind each port by polling the kernel's
socket tables (net.inet.*.pcblist_n, full only for root) once a second.

There is no "any" device on macOS, so one capture runs per network device —
loopback first (this app's own traffic runs over it), then the default
route's device and devices with routable addresses. macOS hands out only
four BPF devices at a time, so anything beyond that is skipped. Each packet
feeds Accumulator.add with the local end first, counted as payload bytes
(the IP length minus the headers) like ETW counts them; loopback packets
feed both ends, as ETW reports both ends.

Port-scan probes match the ETW events ScanWatch expects: an inbound TCP SYN
to a listening port is an accepted connection ("open"), a SYN to a port
nothing listens on or UDP to an unbound port is a dropped packet ("closed").
"""
from __future__ import annotations

import ctypes
import os
import select
import struct
import subprocess
import sys
import threading
import time

import netwatch

if not sys.platform == "darwin":
    raise ImportError("pcapcap is the macOS capture module")

# libpcap, in the dyld shared cache (not on disk as a file, loads all the same).
_pcap = None
for _path in ("/usr/lib/libpcap.dylib", "libpcap.dylib"):
    try:
        _pcap = ctypes.CDLL(_path, use_errno=True)
        break
    except OSError:
        pass
if _pcap is None:
    raise ImportError("libpcap not found — packet capture on macOS needs it")

_pcap.pcap_create.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
_pcap.pcap_create.restype = ctypes.c_void_p
_pcap.pcap_activate.argtypes = [ctypes.c_void_p]
_pcap.pcap_activate.restype = ctypes.c_int
_pcap.pcap_close.argtypes = [ctypes.c_void_p]
_pcap.pcap_close.restype = None
_pcap.pcap_datalink.argtypes = [ctypes.c_void_p]
_pcap.pcap_datalink.restype = ctypes.c_int
_pcap.pcap_geterr.argtypes = [ctypes.c_void_p]
_pcap.pcap_geterr.restype = ctypes.c_char_p
_pcap.pcap_get_selectable_fd.argtypes = [ctypes.c_void_p]
_pcap.pcap_get_selectable_fd.restype = ctypes.c_int
_pcap.pcap_dispatch.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
_pcap.pcap_dispatch.restype = ctypes.c_int
_pcap.pcap_breakloop.argtypes = [ctypes.c_void_p]
_pcap.pcap_breakloop.restype = None
for _fn, _rc in (("pcap_set_snaplen", ctypes.c_int), ("pcap_set_promisc", ctypes.c_int),
                 ("pcap_set_timeout", ctypes.c_int), ("pcap_set_buffer_size", ctypes.c_int),
                 ("pcap_set_immediate_mode", ctypes.c_int), ("pcap_setnonblock", ctypes.c_int)):
    getattr(_pcap, _fn).argtypes = [ctypes.c_void_p, ctypes.c_int]
    getattr(_pcap, _fn).restype = _rc
_pcap.pcap_setnonblock.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p]
_pcap.pcap_compile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p,
                               ctypes.c_int, ctypes.c_uint]
_pcap.pcap_compile.restype = ctypes.c_int
_pcap.pcap_setfilter.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_pcap.pcap_setfilter.restype = ctypes.c_int
_pcap.pcap_freecode.argtypes = [ctypes.c_void_p]
_pcap.pcap_freecode.restype = None
_pcap.pcap_findalldevs.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_char_p]
_pcap.pcap_findalldevs.restype = ctypes.c_int
_pcap.pcap_freealldevs.argtypes = [ctypes.c_void_p]
_pcap.pcap_freealldevs.restype = None

PKT_HANDLER = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


class BpfProgram(ctypes.Structure):
    _fields_ = [("bf_len", ctypes.c_uint), ("bf_insns", ctypes.c_void_p)]


class PcapAddr(ctypes.Structure):
    _fields_ = [("next", ctypes.c_void_p), ("addr", ctypes.c_void_p),
                ("netmask", ctypes.c_void_p), ("broadaddr", ctypes.c_void_p),
                ("dstaddr", ctypes.c_void_p)]


class PcapIf(ctypes.Structure):
    _fields_ = [("next", ctypes.c_void_p), ("name", ctypes.c_char_p),
                ("description", ctypes.c_char_p), ("addresses", ctypes.c_void_p),
                ("flags", ctypes.c_uint)]


# Link types this module parses: BSD loopback (4-byte host-order family
# header), Ethernet (with VLAN tags), raw IP, OpenBSD-style loopback and the
# 4-byte family header of DLT_IPNET.
DLT_NULL, DLT_EN10MB, DLT_RAW, DLT_LOOP, DLT_IPNET = 0, 1, 12, 108, 226
RAW_DLTS = (DLT_RAW, 101, 14)
AF_INET, AF_INET6 = 2, 30              # what the family headers hold
PCAP_IF_UP, PCAP_IF_RUNNING = 2, 4
SNAPLEN = 160          # IP + a couple of extension headers + TCP/UDP header
FILTER = b"tcp or udp"
POLL_SECS = 0.25       # socket-table polls; ETW names processes itself, this
                       # can only poll, and fresh sockets need a quick refresh
TREE_SECS = 2.0        # this app's process tree, like EtwCapture's watcher
TCP_SYN, TCP_ACK = 0x02, 0x10
PCAP_ERROR_BREAK = -2  # pcap_dispatch after pcap_breakloop: our own stop
RECENT_TTL = 5.0       # how long a port this process sent from still counts
                       # as bound, so a fast reply isn't a scan probe


def _normalize(raw4: bytes) -> bytes:
    """An IPv4 address as the 16-byte right-aligned form the socket tables use."""
    return b"\x00" * 12 + raw4


def _is_global(addr: bytes) -> bool:
    """Can an interface with this address talk to other machines?"""
    if addr[:12] == b"\x00" * 12:       # IPv4 in the last 4 bytes
        first = addr[12]
        return first not in (0, 127) and first < 224 and addr[12:14] != b"\xa9\xfe"
    if addr == b"\x00" * 16 or addr[0] == 0xFF:
        return False                    # unspecified or multicast
    prefix = addr[0] << 8 | addr[1]
    return not 0xFE80 <= prefix < 0xFEC0    # not link-local


def _default_ifaces() -> set[str]:
    """The devices the routing table sends traffic out on."""
    out = set()
    for argv in (["/usr/sbin/route", "-n", "get", "default"],
                 ["/usr/sbin/route", "-6", "-n", "get", "default"]):
        try:
            text = subprocess.run(argv, capture_output=True, text=True, timeout=2).stdout
        except OSError:
            continue
        for line in text.splitlines():
            if line.strip().startswith("interface:"):
                out.add(line.split(":", 1)[1].strip())
    return out


def _ipstr(raw16: bytes, v6: bool) -> str:
    if v6:
        return netwatch._ip(raw16, netwatch.AF_INET6)
    return netwatch._ip(raw16[12:], netwatch.AF_INET)


def _parse_ip(ip: bytes):
    """(proto, sport, dport, src16, dst16, payload, flags, v6) of one IP packet.

    src16/dst16 are the 16-byte right-aligned forms (IPv4 in the last 4
    bytes), payload is the TCP/UDP payload size from the IP header, so a
    snaplen-truncated packet still counts its full bytes. None if this
    packet has no usable TCP/UDP header (fragments, ESP, truncation).
    """
    version = ip[0] >> 4
    if version == 4:
        if len(ip) < 20:
            return None
        ihl = (ip[0] & 0xF) * 4
        if ihl < 20 or len(ip) < ihl:
            return None
        total, = struct.unpack_from(">H", ip, 2)
        frag, = struct.unpack_from(">H", ip, 6)
        if frag & 0x1FFF:               # not the first fragment: no ports
            return None
        proto, src, dst = ip[9], _normalize(ip[12:16]), _normalize(ip[16:20])
        off, body = ihl, total - ihl
        l4 = ip[ihl:]
    elif version == 6:
        if len(ip) < 48:
            return None
        paylen, = struct.unpack_from(">H", ip, 4)
        if not paylen:                  # jumbogram
            return None
        src, dst = ip[8:24], ip[24:40]
        proto, off = ip[6], 40
        # Walk the extension headers (hop-by-hop, routing, destination
        # options, AH; fragment: drop all but the first).
        while proto in (0, 43, 60, 51):
            if len(ip) < off + 2:
                return None
            step = (ip[off + 1] + 1) * 8 if proto != 51 else (ip[off + 1] + 2) * 4
            proto, off = ip[off], off + step
        if proto == 44:
            if len(ip) < off + 8:
                return None
            frag, = struct.unpack_from(">H", ip, off + 2)
            if frag >> 3:
                return None
            proto, off = ip[off], off + 8
        if proto not in (6, 17):
            return None
        body, l4 = paylen - (off - 40), ip[off:]
    else:
        return None
    if proto == 6:
        if len(l4) < 20:
            return None
        sport, dport = struct.unpack_from(">HH", l4, 0)
        hl = (l4[12] >> 4) * 4
        if hl < 20:
            return None
        flags = l4[13]
    else:
        if len(l4) < 8:
            return None
        sport, dport = struct.unpack_from(">HH", l4, 0)
        hl, flags = 8, 0
    return (proto, sport, dport, src, dst, max(body - hl, 0), flags, version == 6)


class PcapCapture:
    """Feeds the port view from live packets, like server.py's EtwCapture."""

    def __init__(self, acc, own_port: int = 0, owner_pid: int | None = None,
                 scans: netwatch.ScanWatch | None = None) -> None:
        self.acc = acc
        self.scans = scans
        self.probe_log = None   # debugging: called with every probe event before filtering
        self.names = netwatch.process_name
        # This app's own traffic: its web server's port, and the processes it
        # runs as (this one, plus the window).
        self.own_port = own_port
        self._roots = {os.getpid()} | ({owner_pid} if owner_pid else set())
        self.own_pids = frozenset(self._roots)
        self._halt = threading.Event()
        self._thread: threading.Thread | None = None
        self._devs: list[dict] = []
        self._local: set[bytes] = set()     # this machine's addresses, normalized
        # The socket tables, refreshed by _poll: pid of the socket for a port
        # pair, with fallbacks for wildcard-bound sockets and fresh ports.
        self._tcp_exact: dict[tuple, int] = {}
        self._tcp_pair: dict[tuple, int] = {}
        self._tcp_lpid: dict[int, int] = {}     # listening sockets, by port
        self._tcp_any: dict[int, int] = {}
        self._tcp_open: set[int] = set()        # ports with a listener
        self._udp_port: dict[int, int] = {}
        self._udp_bound: set[int] = set()
        self._recent: dict[tuple, float] = {}   # (proto, port) sent from, lately
        self._poll_at = 0.0
        self._tree_at = 0.0

    # -- device handling ----------------------------------------------------

    def _devices(self) -> list[tuple[str, set[bytes]]]:
        """Devices worth capturing on, most important first.

        macOS hands out only four BPF devices at a time, so the order matters:
        loopback (this app's own traffic), the default route's device, then
        devices with a routable address, then the rest. Whatever the four
        slots don't reach is skipped at open time.
        """
        alldevs, err = ctypes.c_void_p(), ctypes.create_string_buffer(256)
        if _pcap.pcap_findalldevs(ctypes.byref(alldevs), err) != 0 or not alldevs.value:
            print(f"Couldn't list capture devices: {err.value.decode(errors='replace')}", flush=True)
            return []
        out = []
        node = alldevs.value
        while node:
            dev = PcapIf.from_address(node)
            node = dev.next
            if dev.flags & (PCAP_IF_UP | PCAP_IF_RUNNING) != PCAP_IF_UP | PCAP_IF_RUNNING:
                continue
            addrs = set()
            anode = dev.addresses
            while anode:
                sa = PcapAddr.from_address(anode)
                anode = sa.next
                if not sa.addr:
                    continue
                raw = ctypes.string_at(sa.addr, 28)
                if raw[1] == AF_INET and raw[0] >= 16:
                    addrs.add(_normalize(raw[4:8]))
                elif raw[1] == AF_INET6 and raw[0] >= 28:
                    addrs.add(raw[8:24])
            if addrs:
                out.append((dev.name.decode(errors="replace"), addrs))
        _pcap.pcap_freealldevs(alldevs.value)
        defaults = _default_ifaces()

        def rank(item: tuple[str, set[bytes]]) -> tuple:
            name, addrs = item
            return (name != "lo0",              # loopback first, always
                    0 if name in defaults else 1,
                    0 if any(_is_global(a) for a in addrs) else 1,
                    name)
        return sorted(out, key=rank)

    def _open(self, name: str) -> tuple[int | None, str]:
        err = ctypes.create_string_buffer(256)
        p = _pcap.pcap_create(name.encode(), err)
        if not p:
            return None, err.value.decode(errors="replace")
        _pcap.pcap_set_snaplen(p, SNAPLEN)
        _pcap.pcap_set_promisc(p, 0)        # this host's traffic only
        _pcap.pcap_set_timeout(p, 250)
        _pcap.pcap_set_buffer_size(p, 512 * 1024)
        _pcap.pcap_set_immediate_mode(p, 1)  # hand packets over right away
        rc = _pcap.pcap_activate(p)
        if rc < 0:
            msg = _pcap.pcap_geterr(p).decode(errors="replace")
            _pcap.pcap_close(p)
            return None, msg
        _pcap.pcap_setnonblock(p, 1, err)
        prog = BpfProgram()
        if _pcap.pcap_compile(p, ctypes.byref(prog), FILTER, 1, 0xFFFFFFFF) == 0:
            _pcap.pcap_setfilter(p, ctypes.byref(prog))
            _pcap.pcap_freecode(ctypes.byref(prog))
        return p, ""

    # -- capture thread -----------------------------------------------------

    def start(self) -> None:
        devs = self._devices()
        if not devs:
            raise OSError("no network devices to capture on")
        names = []
        for name, addrs in devs:
            p, msg = self._open(name)
            if p is None:
                print(f"  {name}: {msg}", flush=True)
                continue
            dlt = _pcap.pcap_datalink(p)
            dev = {"pcap": p, "name": name, "dlt": dlt,
                   "fd": _pcap.pcap_get_selectable_fd(p), "dead": False,
                   "cb": PKT_HANDLER(lambda user, hdr, data, _dlt=dlt:
                                     self._on_pkt_c(_dlt, hdr, data))}
            self._devs.append(dev)
            self._local |= addrs
            names.append(name)
        if not self._devs:
            raise OSError("couldn't open any capture device "
                          "(capturing needs administrator rights)")
        print(f"Capturing packets on: {', '.join(names)}", flush=True)
        self._thread = threading.Thread(target=self._reader, name="pcap", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        for dev in self._devs:
            _pcap.pcap_breakloop(dev["pcap"])
        if self._thread is not None:
            self._thread.join(2)
            self._thread = None
        for dev in self._devs:
            _pcap.pcap_close(dev["pcap"])
        self._devs = []

    def _reader(self) -> None:
        try:                # tables first, so packets from the first moment
            self._poll()    # attribute to sockets that already exist
        except Exception:
            pass
        while not self._halt.is_set():
            try:
                fds = [dev["fd"] for dev in self._devs if not dev["dead"]]
                if fds:
                    ready = select.select(fds, [], [], 0.25)[0]
                    for fd in ready:
                        for dev in self._devs:
                            if dev["fd"] == fd and not dev["dead"]:
                                while True:
                                    n = _pcap.pcap_dispatch(dev["pcap"], 128, dev["cb"], None)
                                    if n < 0:
                                        if n != PCAP_ERROR_BREAK:   # our own stop
                                            dev["dead"] = True
                                            msg = _pcap.pcap_geterr(dev["pcap"]).decode(errors="replace")
                                            print(f"  {dev['name']}: capture stopped: {msg}",
                                                  flush=True)
                                        break
                                    if n < 128:
                                        break
                if time.monotonic() - self._poll_at >= POLL_SECS:
                    self._poll_at = time.monotonic()
                    self._poll()
            except Exception:   # a dead device or a bad poll must not stop capture
                pass

    def _on_pkt_c(self, dlt: int, hdr: int, data: int) -> None:
        """libpcap's callback: never let anything escape into its thread."""
        try:
            caplen, = struct.unpack_from("<I", ctypes.string_at(hdr, 24), 16)
            self._on_packet(dlt, ctypes.string_at(data, caplen))
        except Exception:
            pass

    def _on_packet(self, dlt: int, pkt: bytes) -> None:
        if dlt == DLT_EN10MB:
            if len(pkt) < 14:
                return
            etype, = struct.unpack_from(">H", pkt, 12)
            off = 14
            while etype in (0x8100, 0x88A8):    # VLAN tag(s)
                if len(pkt) < off + 4:
                    return
                etype, = struct.unpack_from(">H", pkt, off)
                off += 4
            if etype not in (0x0800, 0x86DD):
                return
            ip = pkt[off:]
        elif dlt in (DLT_NULL, DLT_IPNET):
            if len(pkt) < 4:
                return
            family, = struct.unpack_from("<I", pkt, 0)
            if family not in (AF_INET, AF_INET6):
                return
            ip = pkt[4:]
        elif dlt == DLT_LOOP:
            if len(pkt) < 4:
                return
            family, = struct.unpack_from(">I", pkt, 0)
            if family not in (AF_INET, AF_INET6):
                return
            ip = pkt[4:]
        elif dlt in RAW_DLTS:
            ip = pkt
        else:
            return
        parsed = _parse_ip(ip)
        if parsed is None:
            return
        proto, sport, dport, src, dst, size, flags, v6 = parsed
        here, there = src in self._local, dst in self._local
        if not here and not there:
            return                              # routed through, not ours
        is_tcp = proto == 6
        idx = netwatch.TCP if is_tcp else netwatch.UDP
        if here and there:
            # Loopback: as ETW does, both ends see this packet, each as its
            # own send or receive.
            pid_s = self._pid(proto, sport, dport, src, dst)
            pid_d = self._pid(proto, dport, sport, dst, src)
            own_port = not v6 and src[12] == 127 and self.own_port in (sport, dport)
            self._note_port(idx, sport)
            self._note_port(idx, dport)
            self.acc.add(sport, dport, size, idx, True, pid_s,
                         pid_s in self.own_pids or own_port)
            self.acc.add(dport, sport, size, idx, False, pid_d,
                         pid_d in self.own_pids or own_port)
            return
        if here:                                # sending
            pid = self._pid(proto, sport, dport, src, dst)
            self._note_port(idx, sport)
            self.acc.add(sport, dport, size, idx, True, pid, pid in self.own_pids)
            return
        # Receiving: the local end is the destination. This is also where
        # port-scan probes show up, as the ETW drop and accept events did.
        pid = self._pid(proto, dport, sport, dst, src)
        self.acc.add(dport, sport, size, idx, False, pid, pid in self.own_pids)
        if self.scans is None:
            return
        remote, local = _ipstr(src, v6), _ipstr(dst, v6)
        if is_tcp:
            # A SYN (not SYN+ACK) to a listening port will be accepted; to
            # any other port the kernel resets it.
            if not (flags & TCP_SYN) or flags & TCP_ACK:
                return
            if self.probe_log:
                self.probe_log("syn", proto, local, dport, remote, sport, 0)
            if dport in self._tcp_open:
                if not netwatch.ignorable(remote):
                    self.scans.probe(remote, dport, netwatch.TCP, "open", sport)
            elif not netwatch.ignorable(remote, local):
                self.scans.probe(remote, dport, netwatch.TCP, "closed", sport,
                                 ("pcap", "no listener"))
        else:
            # UDP to an unbound port makes the kernel send port-unreachable.
            if self.probe_log:
                self.probe_log("udp", proto, local, dport, remote, sport, 0)
            if (dport not in self._udp_bound and not self._sent_from(idx, dport)
                    and not netwatch.ignorable(remote, local)):
                self.scans.probe(remote, dport, netwatch.UDP, "closed", sport,
                                 ("pcap", "unbound"))

    # -- process attribution --------------------------------------------------

    def _sent_from(self, idx: int, port: int) -> bool:
        """Did this process send from this port lately? (see _note_port)"""
        t = self._recent.get((idx, port))
        return t is not None and time.monotonic() - t <= RECENT_TTL

    def _note_port(self, idx: int, port: int) -> None:
        """A port this process just sent from: replies to it aren't scan probes.

        The socket tables are polled, so a socket created milliseconds ago
        isn't in them yet; this remembers the port until the tables catch up.
        """
        if len(self._recent) > 1024:
            cut = time.monotonic() - RECENT_TTL
            self._recent = {k: t for k, t in self._recent.items() if t > cut}
        self._recent[(idx, port)] = time.monotonic()

    def _pid(self, proto: int, lport: int, fport: int, laddr: bytes, faddr: bytes) -> int:
        """The process behind a packet's local socket, best effort.

        The exact socket first (a server bound to all addresses stores a
        wildcard, so the port pair comes next), then a listener on the port.
        """
        if proto == 6:
            pid = self._tcp_exact.get((lport, fport, laddr, faddr))
            if pid is None:
                pid = self._tcp_lpid.get(lport)
            if pid is None:
                pid = self._tcp_pair.get((lport, fport))
            if pid is None:
                pid = self._tcp_any.get(lport)
        else:
            pid = self._udp_port.get(lport)
        return pid or 0

    def _poll(self) -> None:
        """Refresh the socket tables and this app's process tree."""
        tcp = netwatch._pcblist_n("net.inet.tcp.pcblist_n")
        udp = netwatch._pcblist_n("net.inet.udp.pcblist_n")
        if not tcp and not udp:
            return      # a failed read: keep the previous tables
        exact, pair, lpid, any_pid, open_ports = {}, {}, {}, {}, set()
        for lport, fport, vflag, laddr, faddr, pid in tcp:
            if fport:
                exact[(lport, fport, laddr, faddr)] = pid
                pair[(lport, fport)] = pid
            else:
                lpid[lport] = pid
                open_ports.add(lport)
            any_pid[lport] = pid
        udp_port, bound = {}, set()
        for lport, fport, vflag, laddr, faddr, pid in udp:
            udp_port[lport] = pid
            bound.add(lport)
        self._tcp_exact, self._tcp_pair = exact, pair
        self._tcp_lpid, self._tcp_any = lpid, any_pid
        self._tcp_open = open_ports
        self._udp_port, self._udp_bound = udp_port, bound
        if time.monotonic() - self._tree_at >= TREE_SECS:
            self._tree_at = time.monotonic()
            try:
                self.own_pids = netwatch.process_tree(self._roots)
            except OSError:
                pass
