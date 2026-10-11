# OpenYI local01-wifi01: release and watchdog audit

**Recommended OpenYI firmware from 11 October 2026:** `ak3918e-local01-wifi01`,
version `6.0.24.10_202610110001`, for the pinned AK3918E / GC1084 reference camera.
It supersedes original local01 and is now the interactive and command-line build
default. Original patch profiles and build receipts remain unchanged.

## Installed release evidence — 11 October 2026

The owner completed the original local01 → local01-wifi01 upgrade through the
interactive workshop. The saved installation report records the commit,
installed-version/binary checks and complete B payload readback as successful.
An independent offline check of the saved files confirmed:

| Check | Evidence |
| --- | --- |
| Fresh backups | Two complete NOR reads; approved original local01 filesystem and kernel CRC checks pass; FTP worker restoration verified. |
| Post-flash readback | Exactly 8,388,608 bytes. All 2,826,240 bytes of the installed application payload match the verified `usr.sqsh4`. |
| Installed release | `6.0.24.10_202610110001`; update image SHA-256 `cd3dd40cc184506c1f391ff5a19c0e46893ceba5aa756d6e9320b5cfcd974b19`. |
| Pairing and live video | The owner reports successful operation using the existing pairing; no reset, new QR or key re-import was needed. |
| Displayed frame rate | The owner reports a steady 15.0 fps, compared with varying 14.x before, and reconfirmed this in a later observation. This is the app's displayed rate, not an independently measured throughput/latency benchmark. No causal attribution for the rate change has been established. |
| Disconnect observation | The owner confirmed continued stability, no further disconnects, and accepted the observed watchdog issue as resolved. This includes operation with motion detection and recording active. A timed endurance duration was not recorded. |
| Motion detection and recording | The owner reports both working on the new firmware. Full playback/export/catalogue and A/V correctness checks were not repeated in this observation. |
| Windows process resources | The supplied Task Manager snapshot shows `YiLocal.Windows` at 27.5 MB memory and 0.3% CPU. The owner reports CPU varying from 0.1% to 0.6% with motion detection and recording active. Measurements are scoped to the displayed OpenYI process on this PC. |

The installation and pairing result is verified on **one physical camera**.
This revision still needs extended endurance, playback/export/control/audio
regression checks, genuine link-loss recovery, Internet-blocked operation and
failed-boot recovery qualification. Earlier reset/QR and cold-power-cycle results
belong to original local01 and are not silently relabeled as tests of this revision.
The final audit used saved PC files; no additional camera session was opened
while the owner observed stability.

[releases.json](../releases.json) records current recommendation and qualification.
Build manifests, patch reports and offline receipts keep their original
build-time labels/flags so existing images remain independently reverifiable.
The workshop presents current release guidance separately from those snapshots.

## Observed problem

The owner reported intermittent black video and automatic reconnection, including
one interruption needing three attempts. Stopping the separate Siteledger service
did not eliminate the interruptions. A competing client might still be a separate
factor, but it does not explain all observed failures.

The owner clarified that timing starts when video goes black, with successive
blackouts recorded as laps. Reported intervals, in order, are **3:45, 1:20, 3:39,
5:01, 9:16, 10:09, 14:57, 20:30, and 25:32**, with a few seconds of timing tolerance.
The first recovery succeeded on the third reconnect attempt. Recovery after the
14:57 lap took approximately **20 seconds**; after the 20:30 lap, **21 seconds**.
Recovery after 25:32 was described as quick.
Those recovery durations are consistent with the Wi-Fi restart path below, but
without contemporaneous network/process logging do not identify its trigger.

The first pair sums to 5:05; the second and third intervals sum to 4:59, followed
by a 5:01 lap. Those contain roughly five-minute spacing, but the complete series
does not establish a fixed period or the simple alternating pattern initially
suggested from two laps. In particular, the longer 9:16 and 10:09 laps do not
establish an uninterrupted five-minute cycle. The later 14:57, 20:30 and 25:32
laps further widen the range. Do not treat the timings as proof that these
watchdogs account for every blackout. Client reconnection does not necessarily restart either camera
watchdog; their phases, blocking work and other possible failure causes require
correlation with actual network/session events. The offline caller defects and
the captured Wi-Fi software restart remain separate evidence.

A bounded, read-only observation used ICMP and short FTP status reads, without
opening a video/P2P session, changing settings or writing camera memory:

- A five-minute capture contained one 26-sample ICMP gap, from 07:17:28 to
  07:17:53 UTC. Six status reads also timed out in that interval.
- Camera uptime continued; this was not a full reboot.
- The old `wpa_supplicant` and `udhcpc` processes disappeared. A subsequent
  snapshot found new processes, a new `wifi_run.sh`, and re-created Wi-Fi driver
  workers. The `ipc_main` process still had its original boot-time start value.
- A read of the four-byte P2P status word at `0x4b226c` returned zero.

This supports an actual Wi-Fi software restart during the captured long outage.
It does not establish the cause of every short preview interruption. Private raw
observations remain outside Git. The client's three-second retry delay also means
that a 5–7 second video gap alone does not identify the failing layer.

### Minute-boundary and explicit session-close follow-up

The owner subsequently observed blackouts when the **camera OSD seconds reach
`00`**. This is a reported minute boundary, not evidence that only even-numbered
minutes fail. It has not been independently correlated to a packet capture.
Do not equate that clock with the PC clock: a bounded read of `/proc/stat`'s
`btime` plus `/proc/uptime` at 08:07:23 UTC estimated the camera's system clock
roughly **38 seconds ahead**. That estimate has read/rounding uncertainty and
does not establish the clock offset during earlier failures.

The OSD worker at `0x3fb38` calls `ak_osd_ex_disp_date_time` every 350 ms. The
display routine (`0x7e734`) checks `time()` for a changed second, obtains
`localtime_r()` and formats hours/minutes/seconds. The inspected display path
does not contain a special network teardown at seconds zero. The native
`FrameClock` uses numeric packet timestamps; tests pass ordinary minute/hour
rollovers in both supported timestamp encodings. Neither finding rules out
other firmware scheduling or an actual discontinuity in packets.

The owner then captured **`Disconnected: Camera ended session`**. The native
client emits this reason only when a valid `0xF0` packet arrives from its
connected peer. That particular observed failure is an explicit peer close,
not the native frame-clock jump exception or a receive timeout. It does not
identify which firmware caller requested the close.

Static tracing connects the existing cloud-login watchdog to such a close:

1. `state_statistics` calls `yi_p2p_listen_break` at `0x2c300`.
2. The library wrapper (`0x116bc`) clears its listen flag and calls
   `PPPP_Listen_Break`; the listen wrapper can return after the break.
3. The application's call to `yi_p2p_listen` at `0x2ce74` is followed by
   `deinit` at `0x2ce88`. After waiting for its workers, `deinit` calls
   `yi_p2p_deinit` at `0x2cb50`.
4. Library `yi_p2p_deinit` calls `PPPP_DeInitialize` at `0xee60`; that routine
   calls `PPPP__Close_Inner` for active session sockets at `0x17954`.
5. `PPPP__Close_Inner` sends close at `0x28b50`; the packet builder at `0x34a80`
   sets type `0xF0` with zero payload length at `0x34aa8`–`0x34ab0`.

Library addresses refer to the pinned `libYiP2P.so`
(`f2d965377942f44d4a146d2f4e612b6103e951a0a0005ff4164dcca21ece3eb4`).
There are other close callers, including normal per-session release and SDK
super-device paths. The chain above makes the watchdog a concrete candidate;
it is not a runtime trace proving that it caused the reported `0xF0` event.
The correction changes only the two audited watchdog consumers.

A later six-minute, read-only lifecycle capture caught the two failure layers
separately. At 08:22:02 UTC, `state_statistic` thread 9323 and the active
`stream_send_thr` were still present. At 08:22:04 the watchdog had disappeared;
at 08:22:06 a new watchdog (10476) and new SDK workers were present, while the
old stream-sending thread was gone. A replacement stream-sending thread appeared
by 08:22:12. ICMP and FTP remained available through this worker turnover.
`ipc_main` PID 443 retained start value 713 throughout, and the original
`net_chk_thread` and outer `yi_p2p_thread` also survived.

The old watchdog start value was 4,086,169 ticks. At the last sample containing
it, uptime was 41,165.23 seconds; at the first sample without it, uptime was
41,167.25 seconds. `/proc/443/auxv` confirms `AT_CLKTCK = 100`. Its observed exit
age was therefore approximately 303.5–305.6 seconds, subject to the non-atomic
status reads, matching the statically derived 305-second failure path.
This is runtime evidence of P2P worker teardown without restarting the main
application or losing LAN connectivity. It is still not an instruction trace
or a packet capture proving which caller emitted the owner's particular `0xF0`.

The same capture later recorded a separate 26-sample ICMP gap, from 08:25:01 to
08:25:26 UTC, with 13 FTP status timeouts. After recovery, `wifi_run.sh`,
`wpa_supplicant` and `udhcpc` had start times within that outage. PID 443, the
network watchdog and the outer P2P worker still retained their original start
values; even the new `state_statistic` thread 10476 survived this second event.
That separates a Wi-Fi software restart from the earlier P2P lifecycle restart.
The capture comprised 360 ICMP samples and 180 status attempts. Every successful
status-word read returned zero. All observation connections were closed after
the bounded capture and final process snapshot.

The session-close packet is **not a Unix signal**. In the separate network
recovery path, the original `sbin/wifi_manage.sh` stop branch explicitly runs
`killall -15 wifi_run.sh` (SIGTERM), then calls its `wifi_stop` function, which
invokes `/usr/sbin/wifi_station.sh stop`. This does not establish a SIGTERM to
`ipc_main`; its unchanged start time in the captured outage supports that
distinction. No additional signal handling or recovery script was patched.

### Retaining the client error

An independent native UI-status bug was reproduced: after publishing the
disconnect error, `CameraSession` cleanup calls `MotionRecorder.ConnectionEnded`,
which emits a reset state. The armed motion handler replaced the error with
"Waiting for motion" before the three-second retry. The handler now publishes
motion status only while the camera client is connected. A simulated peer-close
test with motion recording armed verifies that cleanup leaves the original
error visible until the retry, without disarming recording.

Native sessions also write best-effort local connection history to
`%LOCALAPPDATA%\YI Local\diagnostics\connections.jsonl`, rotating to one
`connections.previous.jsonl` at 1 MiB. Entries include PC UTC, session/attempt,
connection stage, error, last-packet age, recording mode and the last two raw
video timestamp/sequence headers. They exclude profile credentials, UID,
authentication packets and media payloads; known key/UID strings are redacted
from error text. Failure to write diagnostics cannot stop a camera session.
This history is generated by the updated app, not retroactively by an older
running executable. No extra camera connection is created by logging.

## Caller and return-value evidence

Addresses are A32 virtual addresses in the pinned stock `anyka_ipc` build input
(`4936afbacdebbbe768bd7537926b04cf1f43e3bd29135290488a214fc49e7c89`).

| Routine / site | Actual behavior | Consequence without vendor login |
| --- | --- | --- |
| `state_statistics`, entry `0x2c21c`, call `0x2c278` | Calls `yi_p2p_login_status_check(pointer)`, then reads the **output byte** from the stack at `0x2c27c`. The integer return is not the login boolean. | After 31 missing-login results, calls `yi_p2p_listen_break` at `0x2c300` and clears `0x4b226c`. |
| `libYiP2P.so`: `yi_p2p_login_status_check` `0x116a8` → `PPPP_LoginStatus_Check` `0x1f208` | Writes a status byte based on the SDK login timestamp being at most 60 seconds old. Returns zero on the normal status-query path; other results indicate errors. | Returning success from a retired packet sender cannot create the missing login acknowledgement/timestamp. |
| `yi_p2p_get_connect_status`, `0x2cb6c` | Reads `0x4b226c`; `state_statistics` sets this to one after a nonzero SDK login byte. | This does not measure local Wi-Fi association or a connected local viewer. |
| `net_check_internet`, `0x25550` | Converts that P2P status word to zero/one. | Intentionally absent vendor login becomes network failure. |
| `net_chk_thread`, entry `0x25690`, call `0x25ae0` | Requires `net_check_internet() == 1`. After 30 failures reaches `net_reconnect_wifi` at `0x25c7c`. | Restarts otherwise healthy Wi-Fi on a roughly five-minute cycle. |
| `net_reconnect_wifi`, `0x255e8` | Runs `wifi_manage.sh stop`, waits five seconds, runs `wifi_manage.sh start`, then waits 15 seconds. | Interrupts all local traffic; recovery can take longer than one client retry. |

The listener initially waits five seconds, then retries every ten seconds: its
31st failure occurs at about 305 seconds, excluding work time. The network
watchdog waits ten seconds per inner-loop failure; its 30th failure invokes
Wi-Fi recovery after roughly 300 seconds in that loop. Their independent timing
can produce both a short session interruption and a longer network outage.

This is a remaining cloud dependency in local01. HMAC/AES and owner-key retention
do not need changing to correct these paths. The packet-sender audit included
PLT aliases, not just calls to function entries. Several sender results are
ignored in UDP/listen paths; some TCP/proxy paths test negative results. Guards
and explicit failure returns remain unchanged: there is no evidence here that
pretending a blocked WAN send succeeded would be a correct repair.

## Minimal correction

The new profile adds only these two ranges to the original local01 patches:

| Address | Before | After |
| --- | --- | --- |
| `0x25ae0` | `bl net_check_internet` | `bl net_check_wifi_connect_status` (`0x25364`) |
| `0x2c278`–`0x2c27c` | `bl yi_p2p_login_status_check; ldrb r7, [sp, #15]` | `bl net_check_wifi_connect_status; mov r7, r0` |

That is three instructions / 12 bytes of replacement ranges. The existing local
probe requires a running supplicant, successful `wpa_cli` status containing
`wpa_state=COMPLETED`, and a configured `wlan0` IP address. Its contract is
**one for local connectivity, zero for failure**. Both consumers accept that
contract; the listener now consumes the return register instead of its former
cloud-status out-parameter.

No unconditional healthy value is introduced. Failure counters, recovery calls,
thread shutdown, controls, pairing, owner key, encryption, media and network
restrictions are retained. Healthy LAN operation needs neither Internet access
nor a viewer. No router ping or DNS dependency is added.

The probe does not prove end-to-end reachability, DHCP lease freshness or Wi-Fi
driver health. Those remain properties to observe on hardware. Stock recovery
behavior is preserved, including escalation for sustained failures.

## Offline verification

The mandatory `local01-wifi01` suite retains the original key, authentication,
media, provisioning and network checks. It also executes the actual watchdog ARM
code with modeled command output and clocks:

- Local probe: associated/IP present, absent supplicant, disconnected, missing
  IP, and command failure; return values and ABI checked.
- Both watchdog loops: over one simulated hour with healthy, idle LAN and no
  vendor login, without Wi-Fi restart or listener teardown.
- Both loops retain recovery for prolonged association loss and missing IP.
- Repeated short outages clear failure counters on recovery.
- The listener still respects its normal shutdown flag.
- Two negative controls restore the original call sites and reproduce both
  failures at about five minutes.

These are **16 additional execution cases**, not a physical one-hour soak test.
Build verification requires all 53 patch reassemblies, two byte-identical builds,
full tree/metadata comparison and an independent final pass. Original
local01/local02 receipts retain their original suites; they are not relabeled as
passing these new checks.

The reference build passed **147 named ARM cases**, all **53** reassemblies,
**60** firmware-tooling tests, and the native app checks. Its two independent
packages matched, and the mandatory verification and separate inspection reruns
passed. The original installed local01 execution suite was also rerun and
produced its unchanged receipt. Released application size is
**2,826,240 / 3,100,672 bytes**. Reference `update.tar` SHA-256:

```text
cd3dd40cc184506c1f391ff5a19c0e46893ceba5aa756d6e9320b5cfcd974b19
```

Released version: `6.0.24.10_202610110001`. Application binary SHA-256:

```text
1f3d2b9c72069421cf742de8956dc4cb42e4095b863b3619c557974aceff032a
```

Native setup and Python key export recognize this exact version/hash pair as well
as original local01. They still reject unknown or mismatched binaries before
reading the key. Existing saved pairing uses the same protocol and key. Rebuild
the Windows app before using direct setup import with this revision; the earlier
app recognizes only original local01 for that maintenance action.

## Owner build, upgrade and continued verification

Use the existing workshop, **Build and verify**, and keep the recommended default
`ak3918e-local01-wifi01`. Supply the pinned **original** application SquashFS,
not an already patched image. Inspect the
image and reports before the separate, image-specific flash confirmation.

The first upgrade attempt was safely rejected with `Camera firmware differs
from source`, before backups, staging or a commit: the installer still assumed
stock firmware. It now explicitly supports original local01 to this revision,
using the original local01 binary hashes and the physical-readback-verified
SquashFS fingerprint. The raw backup reader and final launcher retain exact
version checks against that installed source. At the installer fix, the tooling
suite passed 74 tests. See the [installation-source checks](PATCH_WORKFLOW.md#wi-fi-installer).
The updated read-only preflight also passed against the camera's installed
`6.0.24.10_202610100002`: board, updater, BusyBox, all patched binaries and staging
guards matched. This check did not acquire new backups, stage files or flash;
its FTP connection was closed afterward.
The released image and its SHA-256 above are unchanged. Exit and restart an
already-running Python workshop, then inspect/flash the existing build; no
firmware rebuild or return to stock is required.

After installing the release:

1. Check existing saved pairing/live video, with other camera clients stopped.
2. Observe beyond the former five-minute cycles (at least 30 minutes), recording
   the actual error if a disconnect remains. Compare Wi-Fi process start times
   and uptime using read-only diagnostics.
3. Verify recording, controls, audio and reconnection. Separately test a real
   router/link outage and restoration when interruption is acceptable.
4. Repeat with camera Internet access blocked while retaining LAN, then qualify
   concurrent clients separately.

The diagnostic capture did not flash/reset the camera or start another live
stream. The owner subsequently installed the verified correction as recorded
above and accepted the observed watchdog disconnect issue as resolved. Broader
endurance and other-model qualification remain separate from this completed fix.
