# OmniTOP

A dashboard of what a Windows PC or a Mac, and any number of other Windows, Linux
and macOS machines, are doing: CPU, memory, network, disks and graphics card, live,
plus a map of this machine's network traffic port by port.

- **Local** shows this PC: [Overview, CPU, Disk, Network](#overview-cpu-disk-and-network),
  [Memory](#memory), [GPU](#gpu) and [Ports](#ports).
- **Remote** lists the [other machines](#remote-machines) you watch. Click one's icon
  for its own Overview, CPU, Disk, Network, Memory, GPU and Ports.

The app starts with its logo growing to full size as it spins in. Then the name, in big
outlined letters, shoots in from far away out of the middle of the logo, trails streaming
behind it, and comes to rest under it; a quarter of a second later the page shows, about
two seconds in all (a click or a key
skips it; with animation effects turned off, they just fade in). In the desktop
app it plays first thing, before the administrator prompt, and what's
happening (waiting for permission, starting capture) shows under it. Then it opens on
this PC's overview. **Esc**, or the logo, goes back there from any page of this PC or of
a remote machine. The version is at the top right, and in the exe's file properties
(Details) on Windows.

Closing the desktop app switches it off like an old TV: the picture collapses into a
bright line across the middle, the line shrinks to a point in half a second, and the
point flares and is gone.

Beside it, three buttons pick the colors: **Auto** (light or dark, as the OS is set, and
changing when it does), **Light** or **Dark**. The pick is kept for next time, and in
the desktop app the title bar matches it.

Everything comes from the machines themselves: memory size, memory modules and slots,
the graphics card, drives and adapters, the ephemeral port range and so on are read,
not assumed.

## Overview, CPU, Disk and Network

- **Overview**: every page of the machine in small, this PC's or a remote one's, sized to fit
  the window:
  - **CPU** (its average use), **Disk** and **Network** (each drive and adapter) over time;
  - the **GPU**: its load, memory, temperature, power and clock, and its engines over time;
  - **Ports**: traffic in and out, how many ports are active, and the busiest ports over
    the last second (its service, process and traffic), updated once a second, with a
    warning while a port scan or telnet is going on, unless you've dismissed its alert on
    the Ports tab (it's back if the scan goes on probing);
  - the **memory bar** along the bottom, with its labels (just the bar in a short window;
    point at a part for what it is).

  Each panel's title opens its tab, zooming in: the Overview flies past as the tab grows
  out of the panel. Every switch zooms the same way, the Overview being the map of the
  tabs: back to the Overview, a tab shrinks into its panel; from one tab to another, it
  zooms straight in, the new tab growing out of the middle of the one before. A
  narrower window gets two columns, then one. A
  remote machine's GPU and port figures come while its Overview, GPU or Ports tab shows;
  where its agent can't send them (a Mac's, or an older agent's), the panel says why.
- **CPU**: a small graph per thread, or one of their average (C).
- **Disk**: a panel per drive letter on Windows, and per whole disk on Linux and
  macOS.
  - **Two graphs**, one above the other, each with a scale of its own: read and write
    throughput, then read and write IOPS; reads solid, writes dashed, each line with a line
    to its label. The lines show each sample, and the number by a label is where its line
    ends, the latest sample, so it falls the moment the disk slows down. Point at a label to
    make its line stand out. A label's dot hides its line or shows it again (each disk remembers what's
    hidden).
  - **By process.** Click a measure's name to see which processes did it: its graph
    becomes a stack of the four processes that did the most of it over the time shown,
    each named inside its band, and the rest together as Other, with what each is doing now
    along the top. Click the name again, or **All measures**, to go back. On Windows it's
    per drive letter, from the disk events Windows logs (Kernel-Disk, through ETW), which
    name the process that asked for each read and write. Linux counts each process's disk
    I/O over every disk together (`/proc/<pid>/io`, which the omnitop-agent-ports service
    reads), and counts no operations, so IOPS there are the disk's shared out by each
    process's bytes, and say so. A process that starts and ends between two readings (once
    a second) isn't seen on Linux. On Macs, the one-file agent counts each process's from
    its resource usage; the agent this port installs doesn't split it by process.
  - **Pointing at a graph** marks the moment with a dot on each line, and the tip has what
    the lines show there: the sample under the pointer.
  - **The bars**: the I/O size and queue depth, then two stacked bars, latency (reads and
    writes) and busy time (reading and writing, with the total on top), each part named
    beside it. They're two bars because milliseconds and percent can't share a scale.
    Queue depth and busy time are the latest sample (**now**); latency and I/O size are the
    latest operations' (**latest I/O**: the newest sample that had any, within the last
    second), so a few operations now and then don't read as none in between.
  - Latency is how long an operation took, waiting included. The queue depth is how many
    were waiting or under way. Reads and writes overlap, so the time the disk was busy is
    shared out between them by how long each took.
  - On Windows, letters that Windows keeps no figures for, such as network drives and
    cloud storage, are named at the bottom. On Linux, partitions, LVM, RAID, loop devices
    and optical drives aren't shown: the disks under them are. On macOS, each physical
    disk is one panel, and a container's volumes count as part of it.
- **Network**: a graph per adapter. Green is received (↓) and coral is sent (↑), in bits
  per second. The axis runs to the link's speed, or fits the traffic for adapters whose
  link speed means nothing, such as VPNs.
  - **Latency and jitter**, the two bars at the end of each graph, are of round trips from
    the adapter to Google, Microsoft and AT&T (`google.com`, `microsoft.com`, `att.com`,
    each company's own network), over the last 3 seconds. The latency bar stacks the three
    sites' average round trips, each named beside it, with the average of the three on
    top. Jitter is how much one round trip to a site differs from the next to it, averaged
    over the three. While the Network page shows, each site gets a ping twice a second from
    the adapter's own address; a site that doesn't answer pings (some networks block them)
    is timed by the TCP handshake with its HTTPS port instead, and its label says TCP. Lost
    round trips are counted under the bars. Only adapters with a default gateway (IPv4),
    the way to the internet, are measured; the gateway is named by the adapter's name. Point
    at the bars for the details. Agents from 2.2 time only their gateway: one part, named
    so. The Windows and Linux agents time sites, and so does the one-file agent on a Mac;
    the Mac agent this port installs doesn't measure latency yet, so its graphs have no
    latency and jitter bars.
  - Network cards are shown while they have a link.
  - Virtual adapters, such as a VPN's, are added once they carry real traffic: about 64
    kb/s for a second or more.
  - One that loses its link fades in and out for 10 seconds, and goes if it isn't back
    by then.

All graphs share one time axis, sampled 20 times a second by default. Every number is a
3-second average, but disks' (the latest sample, where the line ends: an average trails a
line, most plainly when it falls); the lines show the samples. The amber line is the
3-second average.
Hover a graph to read its value at that moment. At 20 samples/s the graphs show a third
of the chosen time span, so individual samples stay distinguishable.

| Key | Action |
|---|---|
| Esc | Back to this PC's overview |
| Space | Pause / resume the graphs (sampling continues) |
| Up / Down | Faster / slower sampling: 20, 10, 4, 2, 1 per second |
| Left / Right | Shorter / longer time span |
| C | On CPU: a graph per thread ↔ their average |
| M | On this PC's CPU: CPU time ↔ Processor utility (matches Task Manager; Windows only) |
| A | Show / hide the 3-second average line |
| T | Always on top (desktop app) |

## Remote machines

The **Remote** tab lists the machines with each one's operating system, average CPU use,
network adapters and memory. From 12 machines up the graphs are smaller, and as many
machines go to a row as fit. From 100 up it's only numbers: the CPU, and the busiest disk.
**Show** picks one of these whatever the number. Click a machine for everything: the same
pages as for this PC, Ports included. Its Overview grows out of its card as the list flies
past, and the back arrow beside its name (or the Remote tab) zooms back out into the card,
the list where you left it. This PC sits in the middle of the list: Local and Remote zoom
into it and out of it, and from a remote machine, Local goes out into its card and in again.
(With Windows' animation effects turned off, the pages just change.)

Under each machine's name is the IP address it's reached at (what its host name resolves
to, if it was added by name). A machine that can't be reached gets a red X over its icon
and **Connection Issues** under it, says why, and reconnects by itself.

**Found on your network.** OmniTOP looks for agents on this PC's networks: every address of
each IPv4 network of its adapters that are up (the /24 around this PC's address, for a
network wider than /22) is tried on port 7820, and on any other port a watched machine's
agent uses. Where something answers, only its first line is read, which says whether it's
an agent and which, and the connection is closed. That's a few hundred quick connection
attempts, a second or two, when the app starts and every 10 minutes while its window is
open. Agents it finds that aren't in the list are offered above it, with what they run:
**Add** watches one, **Add all** all of them, and **✕** stops it being offered. The line
under the list says which networks are looked at and when; **Look now** looks at once,
and **Stop looking** stops it for good (it's in the settings, like what isn't to be
offered). On a network someone else manages, ask first: a sweep like this can set off
their intrusion detection.

**Add machine** asks for the machine's host name or IP address, the agent's TCP port,
its operating system, and a name if you want another than its own. **Test connection**
tries it before you add it. The same form has the steps to install the agent, with the
commands filled in. Point at a machine in the list for the buttons that move, edit and
remove it.

Each machine runs an agent that streams its numbers:

- **Windows PCs**: the agent is part of `omniTop.exe`. Copy that to the PC and run
  `omniTop.exe --install-agent`. Windows asks for administrator rights, then it:
  - copies itself to `Program Files\omniTop agent`
  - adds a scheduled task, **omniTop agent**, that starts with Windows and runs as
    LOCAL SERVICE, an account with few rights; no one needs to be signed in
  - opens TCP port 7820 for it in Windows Firewall, on private and domain networks

  Run it again with a newer `omniTop.exe` to upgrade. `omniTop.exe --uninstall-agent`
  removes all of it. `omniTop.exe --agent` runs the agent without installing anything,
  until it's closed.
- **Linux machines**: the agent is one Python file,
  [omnitop-agent.py](linux/omnitop-agent.py), for Python 3.6 or later (up to 3.14). Copy
  it there and run `sudo python3 omnitop-agent.py --install`. It:
  - copies itself to `/usr/local/lib/omnitop-agent`, or where `/usr` is read-only, to
    `/var/lib/omnitop-agent` (`--dir FOLDER` chooses another; an upgrade stays where it is)
  - adds a systemd service, **omnitop-agent**, that runs as a throwaway account with no
    rights of its own
  - adds a second one, **omnitop-agent-ports**, for the Ports page (see below)
  - opens TCP port 7820 in firewalld or ufw, if one is running

  `--replace` stops CPU Graph's cpugraph-agent if it has the port, and `--uninstall`
  removes all of it. Without systemd, start `python3 omnitop-agent.py` your own way.

  On **Debian** (13, trixie, and earlier), a minimal install may have neither Python nor
  sudo. As root (`su -`), `apt install python3` if `python3 --version` finds none, and
  run `python3 omnitop-agent.py --install` without sudo. Debian runs no firewall unless
  one was set up: with your own nftables rules, let TCP port 7820 in yourself.

  On **TrueNAS SCALE**, `/usr` is read-only and a TrueNAS update starts from a fresh copy
  of the system, so an agent in `/var/lib` is gone after one. Put it on a pool instead:
  copy it there and run `sudo python3 omnitop-agent.py --install --dir /mnt/POOL/omnitop-agent`.
  It then adds an Init/Shutdown Script (System, Advanced Settings), **OmniTOP agent**, that
  installs it again each time TrueNAS starts. OmniTOP's **Install** and **Update agent**
  work there too: an agent already on a pool is updated in place, and otherwise the result
  says how to move it to one. `--uninstall` removes the script, and leaves the file on the pool.
- **Macs**: two agents, either of which works. Only one can hold the port, so if one is
  installed, remove it before installing the other (`python3 desktop.py
  --uninstall-agent`, or `sudo python3 omnitop-agent.py --uninstall`).
  - **The agent this port ships**, which can watch the Mac's ports (the Ports page): it's
    part of the app folder. Copy that folder, with `desktop.py` in it, to the Mac and run
    `python3 desktop.py --install-agent` there. macOS asks for an administrator password,
    then it:
    - copies the agent's files to `/Library/Application Support/OmniTOP agent`
    - adds a LaunchDaemon, **com.omnitop.agent**, that starts with the system and runs as
      root — root is what lets it watch ports (see below)
    - asks the application firewall to let the agent's Python in

    `python3 desktop.py --uninstall-agent` removes all of it. `python3 agent.py` runs the
    agent without installing anything; as yourself it can't watch ports, and the Ports
    page says so. `sudo python3 agent.py` can. It reads what it shows from macOS itself:
    each CPU's ticks from Mach, memory from its VM statistics (named as Activity Monitor
    names them), adapters' 64-bit counters from sysctl, disks' figures from IOKit (which
    counts no busy time, so busy time and queue depth there come from the time operations
    took), and programs' physical footprints. It doesn't time sites or split disk I/O by
    process yet. Its log is `~/Library/Application Support/PortTrafficViz/agent.log`,
    or installed, `/Library/Logs/omnitop-agent.log`.
  - **The one-file agent**, [omnitop-agent.py](linux/omnitop-agent.py), the same file as
    for Linux, with the Python that Apple's Command Line Tools bring (if `python3
    --version` offers to install them, let it). Copy it to the Mac (Remote Login, in
    System Settings, General, Sharing, lets you use `scp` and `ssh`) and run `sudo
    python3 omnitop-agent.py --install`. It:
    - copies itself to `/usr/local/lib/omnitop-agent`
    - adds a launchd daemon, **org.omnitop.agent**, that runs as `nobody`, an account with
      no rights of its own
    - adds a second one, **org.omnitop.agent-ports**, as root, for which processes do disk
      I/O
    - lets Python take connections, if the Mac's firewall is on

    `--uninstall` removes all of it. A Mac's ports aren't shown yet with this agent. Its
    log is `/var/log/omnitop-agent.log`.

**OmniTOP can install the one-file agent itself, on Linux and Macs.** In the form, give an
account there that can use sudo (or root) and its password, and choose **Install**.
OmniTOP signs in with the OpenSSH client: `ssh.exe`, part of Windows 10 and 11 (if it's
missing, add OpenSSH Client in Settings, System, Optional features), or `ssh` on the PATH
on macOS and Linux. It copies the agent over, runs its `--install --replace` with sudo,
removes the copy and then tests the connection. It's the same for upgrading an agent: a
machine whose agent is older than this OmniTOP's has an **Update agent** button on its
card, which opens the form there (on Windows PCs, at the steps to run there). The password
is only used to sign in and for sudo, and isn't saved anywhere; an SSH key that `ssh`
already uses works as well, and then the password is only for sudo (none if sudo doesn't
ask for one). The first time, the machine's SSH host key is trusted and kept in the app
data folder, `%LOCALAPPDATA%\PortTrafficViz\known_hosts` on Windows and
`~/Library/Application Support/PortTrafficViz/known_hosts` on macOS, and checked against
your own `.ssh/known_hosts` too; if it changes later, it says so and doesn't sign in. It
can't answer one-time codes, and sudo has to work without a terminal; otherwise, use the
steps in the form.

`--agent-port 7821` (the Windows and Mac agents) or `--port 7821` (the one-file agent, on
Linux and macOS) uses another port, and `--listen 192.168.1.20` one address only.

**Upgrading an agent** is the same command again; it keeps its port. It's all or nothing:
if the new version doesn't answer, the one that was there runs again. On Linux it's also
tried out first, before anything changes.

**Agents seldom need upgrading.** Since version 2.1 they don't decide what's worth showing:
besides the usual samples they send whatever raw figures OmniTOP asks for, and OmniTOP makes
sense of them. On Linux that's files of figures under `/proc` and `/sys`, filesystem sizes
and `nvidia-smi`'s columns; on Windows performance counters, drives' totals and sizes; on
macOS drives' totals and sizes through IOKit. Only
figures: serial numbers, hardware addresses, command lines and people's files aren't among
them, whoever asks. The same goes for ports: the agents send traffic per port and the
packets that may be probes, and which of those make a port scan is decided in OmniTOP. So
OmniTOP's scan rules can change without touching the agents. OmniTOP goes on working with
agents from 2.0 on, and says on the page when one can't send what that page needs.

Older agents work too: CPU Graph's own cpugraph-agent, and version 1.9's on Windows. They
send no memory, only throughput and busy time of disks, and no ports. Agents before 2.2
don't measure latency.

**Ports of remote machines.** A remote machine's Ports page is this PC's, for that machine:
the grids, the busiest ports, the bubbles about the processes on a pinned port, and port
scan alerts. Its traffic comes 5 times a second, and only while its Ports page or its Overview is open. Scan
detection runs all the time for every connected machine, whatever page is open. A scan of a
remote machine shows on that machine's Ports page. The machine's card in the list says
it's being scanned, and then when it was, until you click that note (or press Delete on the
machine); the note is kept across restarts, and the scan's details with it, so the
machine's Ports page still has them after OmniTOP has restarted or forgotten the scan. Until you've seen the scan, the Remote tab and
the machine's Ports tab throb. White is the agent's own traffic: the stream to OmniTOP.
What it takes on each system:

- **Windows**: the agent watches the network the way OmniTOP does on this PC, with an ETW
  session of its own, and needs no more rights for it. The session runs only while some
  viewer wants ports or probes, and without ports wanted it only takes the events that
  tell probes. Details of processes it can't open (other accounts') come from what Windows
  tells any program: their path, start time and memory, but not their user.
- **Linux**: watching ports takes root: the packet headers that show UDP traffic and probes,
  and which process has which socket. So that the agent itself needn't run as root, a
  second service, **omnitop-agent-ports**, does that and nothing else. It runs the same
  file with only the rights it needs (`CAP_NET_RAW`, `CAP_SYS_PTRACE`,
  `CAP_DAC_READ_SEARCH`), a read-only system, and no network port: it listens on a unix
  socket, `/run/omnitop-agent/ports`, and answers only root and the omnitop-agent service.
  It captures only while the agent asks. TCP traffic comes from the kernel's socket
  statistics (`sock_diag`), UDP and probes from a packet socket whose filter keeps only UDP
  headers and the first packet of each TCP connection, to and from the machine's own
  addresses (so a router doesn't capture what it forwards). Some kernels, routers' among
  them, have no `inet_diag`: then the sockets come from `/proc/net`, and TCP traffic from
  the packet headers too. Whatever keeps it from watching, and if it isn't running, the
  Ports page says why; the rest of the agent works as before.
- **macOS**: watching ports takes root: a BPF device on each adapter to read packet
  headers. The agent this port installs runs as root, so its Ports page works; run by
  hand, it needs `sudo`. While some viewer wants ports or probes it captures everything —
  BPF has no cheaper mode — on every adapter at once, and sends traffic per port and the
  packets that may be probes, with replies to its own connections and UDP it sent,
  broadcasts, multicast, loopback and traceroutes left out (`netwatch.ProbeFilter`, the
  same filter the other agents use). OmniTOP decides which of those are scans. If it can't
  open a BPF device, the rest of the agent works as before, and the Ports page says why.

Latency takes ICMP echo (ping). The Windows agent uses Windows' own ping functions, which
need no rights. The Linux agent uses a ping socket, which needs none either where
`net.ipv4.ping_group_range` allows it, as systemd's default does; where it doesn't, the
omnitop-agent-ports service, which may send ICMP, does the pinging for it, and without
that, TCP handshakes, which need no rights, time it. The one-file agent on a Mac times
the same way: a ping socket where allowed, its ports daemon where not, TCP handshakes as
a last resort. OmniTOP tells the agents which sites
to time, so the list can change without replacing them; they time only addresses on the
internet (and their gateways), never anything on their own networks.

Which processes do disk I/O takes, on Windows, an ETW session of the agent's own, as
ports do; on Linux, the omnitop-agent-ports service; on a Mac, the one-file agent's ports
daemon, from each process's resource usage.

The agents only read and run no commands. The connection isn't encrypted or authenticated:
anyone who can reach the port can read the machine's CPU, memory, network and disk activity,
the names of its programs, adapters and drives, and which programs talk to which addresses
on which ports. To limit that, restrict the firewall rule to your PC's address.

The app connects to the agents only while its window is open. The machine you're
looking at sends at the chosen rate. The others send up to 4 samples a second, or fewer
the more of them there are. Shown as numbers, they send no memory either.

The machines are kept in a `settings.json` the app writes, with whether to look for
agents and the ones found that aren't to be offered:
`%LOCALAPPDATA%\PortTrafficViz\settings.json` on Windows,
`~/Library/Application Support/PortTrafficViz/settings.json` on macOS. The first
time on Windows, it takes over the machines in CPU Graph's `settings.ini`.

## Ports

**Adapter** shows the traffic of one network adapter, or of them all, for the machine
shown; each machine remembers its choice. While the adapter chosen isn't connected, it's
all of them, and that one again once it's back. Traffic belongs to the adapter whose
address is this end of it. Port scans are watched on every adapter, whatever's chosen.
Agents before 2.3 send every adapter's together, and so does the Mac agent this port
installs: its picker is greyed, and the page says its agent shows every adapter's traffic
together.

- Ports 1–1024 are a 32 × 32 block of 5 px bars in front.
- Ports 1025–65535 are a 256 × 252 field of 2 px bars behind it, 256 ports per row.
  The darker band is the ephemeral range: the short-lived local ports the system
  assigns to outgoing connections. It's read from the system when the app starts
  (49152–65535 by default on Windows and macOS; `netsh int ipv4 show dynamicport tcp`
  shows it on Windows, `sysctl net.inet.ip.portrange` on macOS). A remote machine's
  agent says its own (on Linux, 32768–60999 by default).
- Bar height shows traffic on a log scale, from 100 b/s up to the scale you pick.
  On the big field, color runs from blue for light traffic through violet to red
  for heavy traffic. Ports 1–1024 run from amber to red instead.
- Each grid's title runs along one of its edges.
- White is traffic the app causes itself, stacked on top of everything else on that
  port. **Hide own traffic** leaves it out of the bars, the totals and the list.
- Traffic is sampled 20 times a second by default. **Samples** changes that to 10, 5,
  2 or 1 a second (this PC only: remote machines send 5 a second). Each bar shows the average over about the last half second, or
  over one sample at 2 or 1 a second.
- The **Busiest ports** list updates once a second; **Update every** above it slows
  that to 2, 3, 4 or 5 seconds, so the rows stay still long enough to click one (the
  choice is remembered). Click a port there to pin it: pinned ports stay at the top of
  the list and are outlined on the grid until you click them again. You can pin as many
  as you like.
- **Pinned to start with**, on every machine's Ports page each time OmniTOP starts:
  22 (SSH), 80 (HTTP) and 443 (HTTPS). These and other common ports say in their row
  what their traffic usually is:

  | Port | | Usually |
  |---|---|---|
  | 22 | SSH | Secure remote shell, SFTP and SCP file copies |
  | 80 | HTTP | Web pages and downloads, unencrypted |
  | 135 | MS RPC | Windows RPC endpoint mapper: DCOM, WMI, remote management |
  | 137 | NetBIOS name | Windows computer names on the local network |
  | 138 | NetBIOS datagram | Network browsing and announcements |
  | 139 | NetBIOS session | Older Windows file and printer sharing (SMB over NetBIOS) |
  | 443 | HTTPS | Encrypted web, and QUIC over UDP |
  | 445 | SMB | Windows file and printer sharing |
  | 3389 | RDP | Remote Desktop |
  | 5900 | VNC | Remote desktop (VNC) |
  | 5985 | WinRM | PowerShell remoting and remote management over HTTP |
  | 5986 | WinRM HTTPS | PowerShell remoting and remote management over HTTPS |

  Pointing at one of them on the grid says the same. The grid labels the ones with
  traffic. Unpin any you don't want; they're pinned again at the next start.
- Rest the pointer on a pinned port for 2 seconds to open a bubble about the
  processes using it:
  - each process's name, description, path, PID, user, memory and start time
  - the process that started it, and the services a svchost runs
  - its connections on that port
  - who's listening on the port

  A bubble stays open until you close it with **×**, and refreshes every few
  seconds. Up to four can be open side by side; trying a fifth says so.
- **Traffic jumps flash.** A port whose traffic suddenly rises well above its
  usual level gets a pulsing cyan patch on the grid and an ↑ in the list. So do
  the ports of a process whose traffic rises that way together. The rise has to
  be at least 4 times its usual level, and big next to everything else (at least
  2 Mb/s and a quarter of all traffic). Flashing stops 3 seconds after the
  traffic settles. A rise that keeps going becomes the new usual level after a
  minute or two.
- **In** and **Out** in the header are bars on the grid's log scale, up to
  1 Gb/s, colored like the big field's bars as traffic rises.
- **Port scans.** A scan is a methodical search through this machine's ports. A
  machine that probes a handful of them isn't scanning, and raises no alert. These
  do:

  | Who | How | Ports probed | Within |
  |---|---|---|---|
  | One machine | In any order | 25 | 1 minute |
  | One machine | In any order, slowly | 40 | 15 minutes |
  | One machine | In order, up or down, at most 8 apart | 15 | 5 minutes |
  | Several machines together | In order, up or down, at most 8 apart | 20 | 5 minutes |
  | Several machines together | In any order, each probing 5 or more that the others don't | 40, or 100 | 1 minute, or 15 |

  Only different ports count, and at least half must be closed or blocked ones.

  - **Alert.** An alert opens at the bottom right of the grid area. It shows who
    is scanning (one machine, or several in one alert), in what order, when it
    started, whether it's still going, and every port probed, with the ones that
    answered (open here) called out.
  - **View.** The view zooms out so both grids fit beside the alert.
  - **Port scan button.** The button next to All | TCP | UDP pulses bright red
    while the scan runs. Click it to bring back the latest alert.
  - **Ports tab.** Throbs red while a scan of the machine shown is under way, whatever
    page is open.
  - **Grid.** Each probed port's square lights up red for a second.
  - **Other tabs.** A scan that began while its Ports page wasn't showing makes the tabs
    that lead there throb until that page is opened: the Ports tab, Local if Remote is
    open, and for a remote machine the Remote tab. Its card in the list says so too.

  A scan is over once no probe has come for about 3 seconds, or 30 if several
  machines are making it, or up to 2 minutes for a slow one. If it starts again
  after that, it's a new scan with its own alert. Dismiss an alert with **×**.
- **Telnet.** Any traffic on port 23, at either end, or a connection accepted there,
  raises a **Telnet in use** alert: telnet sends everything, passwords included, as
  plain text. It says whether the machine's own telnet server is in use or it's using
  another's, with whom and which program, and how much. Port 23 goes to the top of the
  list in red while there's traffic, and the tabs throb as for a scan. A remote
  machine's card says telnet was used there until you click that note, its details kept
  on the machine's Ports page as a scan's are. It's watched
  all the time on this PC; on a remote machine, connections accepted on port 23 always
  count, and traffic counts while its Ports page or its Overview shows. A connection refused on port 23
  is a probe like any other: that's for the scan alerts.
- **Mouse:** roll the wheel (the middle button) over the grid to zoom in and out around
  the pointer, and hold the wheel down and drag to move around; dragging with the left
  button moves it too. A line under the grid says so. **Reset view** goes back to the start.
- The sample rate and the Hide own traffic setting are remembered between runs.
- Each machine has its own pinned ports while the app runs, starting with the ones above.

## Memory

- **System memory**: all of RAM as one bar, from 0 on the left to the installed
  size on the right, with a scale sized to the memory found. It's split into what
  the memory holds, each kind in its own color:
  - in use, in greens for programs (process memory, compressed, mapped files,
    shared memory) and pinks for the kernel (paged pool, nonpaged pool, page
    tables, other kernel memory)
  - modified, standby and free
  - hardware reserved, the memory the firmware keeps for devices, at the far right
  Each kind is labelled with its size on a line that leaves the bar at an angle and
  runs to where there's room. Neighbours alternate above and below the bar, so small
  kinds next to each other spread out. A label that has no room is left off; the
  legend and hover still name it.
- Lines under the bar show the totals Task Manager uses: **In use**, **Available**
  (standby plus free), **Cached** (modified plus standby) and **Committed**. Committed
  memory can be more than RAM; then its line ends in an arrow.
- **Memory by program**: the 30 programs using the most RAM, each a segment on the
  same scale as the bar above, labelled the same way. A program's processes are
  added up by name, and its size is the private working set, as in Task Manager's
  Memory column. Then come the other programs, memory in use that no one program
  owns (shared and system), memory not in use, and hardware reserved. Hover a
  program for its process count, working set and committed memory.
- **Physical memory**: the memory slots as the firmware describes them, each module
  drawn as the part it is, grouped by channel, with its brand, size, type, speed,
  rank, voltage, part number and serial number made part of the picture: engraved
  in a heat spreader, printed on a bare module's circuit board, or etched on
  soldered chips. The firmware doesn't say what a module looks like, so the product
  line in its part number picks the look. Empty slots are drawn as open sockets.
  - **Addresses.** The physical address bar below shows what each address holds, from
    0 to the end of RAM: each column is a slice (64 MB or more, at most 600 of them),
    split into in use, modified, standby and free, with the part in use colored by
    what most of it holds. These are real physical addresses, the ones a kernel
    debugger or memory dump shows, with RAM starting and ending where Windows says
    it does. Gaps have no RAM: devices such as the graphics card are mapped there,
    usually just below 4 GB.
  - **Hover the bar** for a column's address range, its page frame numbers, what it
    holds and which parts of it are RAM. Click to copy the range's start address.
  - **Address** at the top points out an address typed in hex, with or without `0x`,
    as debuggers print them (``00000001`a2b3c000`` works), and says what its page
    holds: the list it's on, what it's used for, its priority, and for process memory
    the virtual address it's mapped at. **Esc** in the box clears it.
- Hover anything for details: what each kind of memory is, the standby priorities,
  how much of the paged pool is in the page file, what "other kernel memory" holds,
  the page files, each program, each module, and each address slice's use.
- The page scrolls when it's taller than the window.
- **Samples** sets how often everything on this page updates: 20, 10, 4, 2 or 1 a
  second. **Up** and **Down** change it too. It's remembered between runs. The bars and charts follow every
  sample; the numbers and lists redraw at most 4 times a second, so they stay
  readable.
- **CPU**: over the last 60 seconds. (The GPU has a tab of its own.)
- **Committed memory**: over the last 60 seconds. This is the memory Windows has
  promised to programs, kept in RAM or the page file. It's drawn against memory in
  use and, as a dashed line, the commit limit (RAM plus page file). When committed
  memory reaches the limit, programs can't get more memory until something closes
  or the page file grows. Hover the **Committed** number in the header for the peak
  since Windows started.
- The finer split of memory in use and the physical address map need
  administrator rights, which live mode already has. Without them, the bar splits
  memory in use into programs, compressed, file cache, the pools and drivers, and
  the address bar shows where RAM is, without what each address holds. That's also what
  remote Windows PCs show.
- Remote Linux machines show the kinds of memory Linux has: process memory, shared
  memory, huge pages, kernel slab, page tables, other kernel memory, dirty, page cache
  and free, with swap in place of committed memory. They show programs, but not modules
  or addresses, which only root can read. Graphics cards are NVIDIA's (from `nvidia-smi`)
  and AMD's.
- Remote Macs show the kinds macOS has: programs' memory (Activity Monitor's
  footprint), compressed, file cache, paged and nonpaged kernel memory and drivers,
  with the swap files as the page file on the committed chart. They show programs,
  but the modules are one stick of unified memory, and there's no address map, which
  macOS doesn't expose.

## GPU

The **GPU** tab, between Memory and Ports, has a section for each graphics card of the
machine shown, with every figure OmniTOP can read from it. At the top: its name, maker,
memory, driver, PCIe link and performance state, whether something is holding its
clocks back (power, heat), and its load as a big number.

Then a graph over time of each kind of figure it has, on the same time axis as the
other pages, with 3-second averages by their names (point at a graph for the figures
at that moment):

- **Engines**: each kind of engine's utilization: 3D, compute, copy, video decode and
  encode, video processing; on an Apple silicon Mac, its 3D, tiler and renderer. With
  many lines, the busiest ones' numbers show.
- **Load**: the GPU's own measure of how busy it is, and its memory controller's.
- **Memory**: dedicated memory in use, against the card's size, and shared memory; on
  an Apple silicon Mac instead, the memory wired for the GPU and the pool allocated
  to it.
- **Temperature**, with a dashed line where it starts holding itself back.
- **Power** in watts against its limit, or as a share of the most it draws.
- **Clocks**: graphics, SM and video; and the **memory clock**.
- **Fan**: as a share of its speed, or in rpm.
- **PCIe**: what it receives and sends over the bus.
- **Encoder and decoder**: how busy its video encoder and decoder are.
- **Voltage** and **memory bandwidth**, where the driver says.

Below the graphs: its **processes** (each one's busiest engine and its share of it,
and its dedicated and shared memory), **every reading now** in words (temperature
limits, power limit, each clock against its maximum, fan speed, PCIe link against its
best, encoder sessions and frame rate, why clocks are held back), and each **engine**
on its own, with its clock where the driver gives one. The graphs move at every sample;
these lists change once a second, so they can be read.

Where the figures come from:

- **This PC**: the performance counters Task Manager reads (each engine's utilization,
  overall and by process; dedicated, shared and committed memory, overall and by
  process); D3DKMT, also Task Manager's (names, memory sizes, driver; and, from drivers
  that report them, temperature and its limits, fan speed, power as a share of the most
  it draws, memory clock, each engine's clock and voltage); and for NVIDIA cards, NVIDIA's
  own library that comes with its driver, NVML (power in watts and its limit, every
  clock and its maximum, GPU and memory controller load, encoder and decoder load and
  sessions, fan, PCIe traffic and link, performance state, why clocks are held back,
  temperature limits). No administrator rights are needed. It's read at the
  **Samples** rate above the graphs (up to 20 times a second) while the GPU tab or the
  Overview shows, and not at all otherwise. A remote machine's likewise.
- **Remote Windows PCs**: their agents' performance counters, so engines, memory and
  processes (named by their PID), at the Samples rate but at most 4 times a second.
  Agents from 2.1 on can do this.
- **Remote Linux machines**: NVIDIA cards through `nvidia-smi` (load, memory, temperature,
  power, clocks, fan, PCIe link, encoder and decoder, performance state, why clocks are
  held back, and the processes using it for compute); AMD cards from their files under
  `/sys` (load, memory controller load, memory, temperatures, power and its cap, fan,
  clocks, voltage, PCIe link); Intel's from theirs (clocks). At most twice a second,
  as the agent starts `nvidia-smi` each time. Agents from 2.1 on can do this.
- **This Mac** (Apple silicon): IOReport — the share of time the GPU spends busy,
  under its engines' names (3D, tiler, renderer), and its power draw — and the IOGPU
  driver's own statistics: the memory wired for the GPU and the pool allocated to it.
  No administrator rights are needed. It's read once a second while the GPU tab shows,
  and not at all otherwise.
- **Remote Macs**: their agents don't send GPU figures yet.

## Run it

On Windows, download `omniTop.exe` from the
[latest release](https://github.com/esteed/OmniTOP/releases/latest), or
build it yourself (see below). On macOS, run it from source or build the app
bundle (see below).

| | |
|---|---|
| `omniTop.exe` | The desktop app on Windows. The intro plays, Windows asks for administrator rights, then the view opens in its own window. Close the window to stop. |
| `omniTop.exe --demo` | Simulated machines and traffic, with a port scan now and then, no administrator rights needed. |
| `start.cmd`, `start-demo.cmd` | The same view in your browser on Windows instead, run from source (needs Python). |
| `dist/OmniTOP.app`, or `python3 desktop.py` | The desktop app on macOS (needs pywebview). macOS asks for administrator rights, then the view opens in its own window. Close the window to stop. |
| `python3 server.py --demo` | Simulated machines and traffic on macOS, no rights needed. |
| `python3 server.py` | The same view in your browser on macOS, run from source. It asks for administrator rights, then opens the browser. |

The exe needs nothing installed. It uses the Edge WebView2 runtime that comes with Windows 11.
The macOS app uses the system Python and pywebview (`pip3 install pywebview`).

If you decline the administrator prompt, the window offers **Try again** or
**Show simulated traffic**.

## Build it

On Windows, run `build.cmd`. It needs 64-bit Python 3.10 or later and, the first time, an
internet connection: it sets up pywebview, PyInstaller and Pillow in
`%LOCALAPPDATA%\PortTrafficViz\build` (outside Google Drive) and writes
`dist\omniTop.exe`. Rebuild after editing anything in `web\`, `linux\` or a `.py`.

On macOS, run `bash build_app.sh`. It assembles `dist/OmniTOP.app`: a minimal bundle
that runs the app from its Resources folder with the system Python. It carries the
agent's files, so `--install-agent` works from the bundle too, and
`linux/omnitop-agent.py`, so saving that file from the Remote form works as well.
`python3 tests/mac_smoke.py` tries the one-file agent on this Mac, as OmniTOP would,
and says what came back.

The version is `VERSION` in `server.py`; raise it for each release. The Windows build
stamps it into the exe's file properties. It also draws the icon: a ring split like
the memory bar around a performance graph, each size from 16 to 256 px drawn
separately.

## How it works

`server.py` starts a real-time ETW session on the `Microsoft-Windows-Kernel-Network`
provider, which reports every TCP and UDP send and receive with its byte count,
local port, remote port and process ID. It adds those up per port and pushes a
summary to the view at the chosen sample rate over Server-Sent Events. On macOS,
`pcapcap.py` opens a BPF device on each adapter instead and reads packet headers
directly, adding them up per port the same way.

The app's own traffic is mostly that stream, from the capture process to the
window over 127.0.0.1. Capture counts as its own any traffic on loopback
connections to its own web server port, plus anything sent by its own processes:
the capture process, the window and the window's browser engine (WebView2 on
Windows, WKWebView on macOS). In
demo mode nothing is captured, so the server counts the bytes it sends instead.

`desktop.py` is the app. Its window runs with your normal rights. Capture runs in
a second, elevated copy of the app that has no window and quits when the window
closes. If you start the app as administrator (or root), capture runs in the
window's own process instead. On macOS the helper is started through osascript's
administrator prompt, and runs from the app data folder, because elevated
processes can't always see the user's Documents folder.

Each connection has two ports. A browser fetching a web page uses a dynamic local
port (say 52814) and remote port 443. The **Both ends** filter counts those bytes
at both ports, **Local** only at 52814, and **Remote** only at 443.

`netwatch.py` is behind the bubbles and the scan alerts.

- **Bubbles**: the port's connections and listeners come from the same tables as
  `netstat -ano`. The processes on it come from those, plus the ones capture saw
  moving data on it in the last two minutes. Process details come from the
  process itself, its file's version information, and the service manager.
  Everything shown is what Task Manager and netstat show any user. Command lines
  are left out, so the elevated capture process doesn't pass anything more
  private to the window.
- **Scans**: capture also listens to the `Microsoft-Windows-TCPIP` provider, for
  event 1214. That's a packet the transport layer dropped, such as a probe of a
  port nothing listens on that Windows Firewall discarded. It also counts
  accepted connections (Kernel-Network's accept events) for the ports that
  answer.
- **What isn't a probe**: much of what the system drops isn't aimed at finding ports,
  and is left out.
  - Anything to or from an address that isn't one machine's: broadcast, including
    the subnet's, multicast and loopback, and this PC's own addresses. A scan of this
    PC from itself doesn't count, so test with another machine.
  - Replies to this PC. Resets from a service that refuses its connections, late
    packets of connections it closed, and answers to UDP it sent all arrive at ports
    of its own. Capture reports every TCP connection it starts (event 1002,
    whether or not it succeeds) and every port it sends UDP from, and the
    connection tables fill in what was there before. They're remembered for 15 and 5
    minutes. Packets from a well-known port (below 1024) to a higher one are replies
    too, and so are ones that all come from the same service port.
  - Traceroutes (UDP 33434–33534).
- **In order** means the longest run of ports, each probed after the one before and
  at most 8 from it, so a few out of place don't hide it. Most of the machine's
  ports must belong to the run.
- **Several machines**: machines that look for the same services probe the same
  ports, and keep doing it. Machines sharing out a scan hardly ever probe the same
  one. A scan that comes from many made-up addresses at once (decoys) probes the same
  ports from each, and gets one alert.
- **Not seen**: scans too slow for the table above, and half-open probes of ports
  that are open. The closed ports give the scan away.
- **Without Windows Firewall**: Windows answers probes of closed ports with a reset
  instead of ignoring them. On loopback they're reported as dropped all the same;
  that hasn't been tested with another machine.

`sysmon.py` samples memory and the CPU at the rate chosen on the Memory page and sends
the result on the same stream. `gpumon.py` reads the GPU tab's figures (see GPU above).

- **System memory totals**: modified, standby (by priority), free, the pools and
  driver memory come from the `Memory` performance counters Resource Monitor reads.
  Memory in use is what's left of the usable RAM. Compressed memory is the working
  set of the Memory Compression process, read every 2 seconds because the
  `Process` counters are slow to collect. The page files come from
  `NtQuerySystemInformation` (`SystemPageFileInformation`).
- **System memory map**: it reads a sample of about 65,000 entries from Windows'
  page database, around 1,000 per GB. This uses the same undocumented interface
  as Sysinternals RAMMap (`NtQuerySystemInformation` with
  `SystemSuperfetchInformation`). Each entry says which list a page is on (in use,
  modified, standby, free) and what it's used for. That splits memory in use into
  process memory, mapped files, shared memory, page tables and other kernel memory
  (the pools come from the counters, which are exact), and gives each address
  slice its mix. Reading them all takes about 30 ms on a 128 GB machine. At faster
  rates it reads an interleaved part of them each time (a twentieth at 20 a
  second), so the whole set is read once a second at any rate. The address map
  goes to the view at most 4 times a second. The
  Address box's page is one more entry from the same place.
- **Physical addresses**: where RAM is comes from the same interface, or without
  administrator rights from the resource map in the registry
  (`HARDWARE\RESOURCEMAP\System Resources\Physical Memory`).
- **Programs**: one `NtQuerySystemInformation` call (`SystemProcessInformation`) lists
  every process with its private working set, working set and commit, once a
  second; no rights needed.
- **Memory modules**: from the firmware's SMBIOS tables (`GetSystemFirmwareTable`,
  no rights needed): memory arrays and their slots (type 16), each slot's module
  (type 17), and where memory sits in address space (type 19). The brand comes
  from the part number when it's a known one, since the firmware often names the
  DRAM maker or gives a JEDEC code instead. Serial numbers are shown as the firmware
  gives them; they stay on this PC like everything else here.
- **CPU**: from `GetSystemTimes`.
- **Committed memory**: total, limit and peak come from `GetPerformanceInfo`.
- **On macOS** the same fields come from the mach host statistics (the page lists),
  `proc_pid_rusage` (each program's physical footprint, Activity Monitor's Memory
  column) and `vm.swapusage` (committed memory and the swap files). Programs' names
  come from the process table; unprivileged,
  only your own processes' memory can be read, so the app's live capture runs as
  root. There is no page-database map, and Apple silicon's memory is unified, so
  the address map and the GPU memory bar don't apply; the one memory module is read
  from `system_profiler`.

`perfmon.py` started as [CPU Graph](https://github.com/esteed/CpuGraph)'s sampler, ported
to Python. It reads everything for this PC each tick, on its own clock, at the rate
chosen on its pages.
- **CPU threads**: on Windows, all of them come from one `NtQuerySystemInformation` call;
  on macOS, from the mach `host_statistics64` call.
- **Network**: on Windows, each adapter's counters and link speed come from one
  `GetIfEntry2` call; on macOS, from the `NET_RT_IFLIST2` sysctl table.
  `NetTracker` picks the ones to show, for this PC and for remote machines alike.
- **Disks**: on Windows, each drive letter's running totals, from
  `IOCTL_DISK_PERFORMANCE`, which the `LogicalDisk` performance counters are made from;
  on macOS, the whole disk's from its driver in the IOKit registry.
  `DiskRates` works out everything from
  running totals, for this PC, for remote Windows PCs (the same call), for remote Linux
  machines (`/proc/diskstats`) and for remote Macs (the same IOKit totals).

Each remote machine has its own thread, which connects to its agent, reads samples
and reconnects every 5 s after a failure. Agent timestamps are mapped onto the app's
clock using the fastest network trip seen so far, so all rows line up.

`agent.py` is the Windows and macOS agent, and `linux/omnitop-agent.py` the Linux one,
which also runs on macOS (see Remote machines). They speak `cpugraph-agent`'s protocol
(version 2), with additions that `agent.py` describes: every adapter and disk, memory,
feeds of raw figures, and ports; the Windows agent adds latency and processes' disk
I/O. For a remote machine's scans, the agent leaves out what only it can tell isn't a
probe (replies to connections it made, and to UDP it sent; `netwatch.ProbeFilter` on
Windows and macOS), and the app runs a `ScanWatch` for each machine on what's left. The
Windows and macOS agents use the readers `perfmon.py` and `sysmon.py` use for this PC;
the Windows one needs no rights of its own, the macOS one reads ports only as root. The
Linux one reads `/proc` and `/sys`. Names in the protocol are single words, so `Realtek
2.5GbE` travels as `Realtek_2.5GbE`, with a `label` line carrying the real name. Each of
up to 16 viewers has its own readings and sample rate. With no one watching, they use no
CPU. The agent keeps a short log: `%LOCALAPPDATA%\PortTrafficViz\agent.log` on Windows
(installed, under LOCAL SERVICE's profile:
`C:\Windows\ServiceProfiles\LocalService`), `~/Library/Application
Support/PortTrafficViz/agent.log` on macOS, and installed there,
`/Library/Logs/omnitop-agent.log`.

`latency.py` times round trips from adapters to the sites: on Windows, the adapters with
gateways come from `GetIpForwardTable2`, their addresses from
`GetUnicastIpAddressTable`, and the round trips, timed with the performance counter,
from `IcmpSendEcho2Ex`, or TCP handshakes; this port doesn't time sites on macOS yet.
Its `Window` turns round trips, this PC's or an agent's (the `echo` lines), into each
site's average and jitter, their averages, and losses, over the last 3 seconds — that
half works for remote machines on every OS. `discover.py` looks for agents on this PC's
networks, the same from a Mac as from Windows. `diskio.py` reads Kernel-Disk's events:
the process each read and write was for, and from its disk and offset, its drive letter.
Port traffic is counted per adapter by the local address of each packet (the capture's
events on Windows, sockets and packet headers on Linux); the Mac's capture watches every
adapter at once and says so.

`settings.py` keeps the list of remote machines. The page is `web/`: `shell.js` has the
tabs, `perf.js` the graphs, `disk.js` the disk panels, `views.js` the pages of one machine,
`remote.js` the list of machines, what's found on the network and the form, `memory.js` and
`dimm.js` memory, `app.js` and `watch.js` the ports.

The server only listens on 127.0.0.1 and refuses requests whose `Host` header
isn't its own address.

## Notes

- OmniTOP was called Port traffic until version 1.5. It keeps that version's settings,
  and still uses its folder, `%LOCALAPPDATA%\PortTrafficViz` on Windows,
  `~/Library/Application Support/PortTrafficViz` on macOS.
- For live capture, the program copies itself to its app data folder
  and runs the elevated copy from there, because elevated processes can't always
  see Google Drive, mapped network drive letters, or the user's Documents folder.
- On macOS, live capture needs administrator rights: the app relaunches itself as
  root through osascript's prompt, and its output goes to `/tmp/omniTop-elevated.log`.
  Reading packets for the Ports page needs root too (a BPF device).
- The exe isn't code-signed. Some antivirus products are wary of PyInstaller
  executables in general; if yours quarantines it, add an exception or use
  `start.cmd` instead. The macOS app bundle is unsigned too: the first time it runs,
  macOS may ask you to approve it.
- This shows traffic to and from this machine's own sockets, not other devices
  on your network.
- Under very heavy traffic (hundreds of thousands of packets a second), Python
  can fall behind and ETW drops events, so the bars read low.
