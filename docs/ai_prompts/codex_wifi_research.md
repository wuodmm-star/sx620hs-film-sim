# Task: browser photo transfer over the SX620 HS's own Wi-Fi (static firmware research only)

## Goal
Canon PowerShot SX620 HS (DIGIC 4+, ARM946E-S, little-endian, firmware 1.00B, DryOS), running CHDK 1.6.1.
Today a phone needs Canon's Camera Connect app to get photos over Wi-Fi. We want:

1. The camera makes its own Wi-Fi access point (Canon already has a "camera access point" mode used for
   smartphone connection).
2. CHDK code (running on the camera, RAM only, never flash) serves a small web page: a list of the photos
   on the SD card (thumbnails if possible) and the JPEG files themselves, so **any phone's browser** can view
   and download them, no app.
3. The camera screen shows a **QR code**: first the Wi-Fi join QR (`WIFI:T:WPA;S:<ssid>;P:<password>;;`), then
   the page URL (or, better, a captive portal so the phone opens the page by itself after joining).

Find out how much of this the firmware already provides and exactly how CHDK code could drive it.

## HARD RULES
- **Do NOT touch the camera.** It may be connected by USB. Never run chdkptp.exe or anything that talks to
  USB/PTP, never read or write the SD card, never run anything under `<work>\tools\chdkptp`.
- Static analysis of the files below only. Do not modify or delete any existing file anywhere. Write your own
  files only inside `<work>\wifi_research\` (Ghidra may update its project in
  `<ghidra-project>` and write `<work>\ghidra_dec.log`, that is fine).
- No downloads, no network.

## Material
- `<work>\live\rom_live.bin` — 16 MB ROM from the live camera, base 0xFF000000.
- `live\ramcode_live.bin` (RAM code, ROM FF912534 -> 0x6B1000, 0x32F2A bytes) and `live\data_live.bin`
  (initialised data, ROM FF8FA98C -> 0x1900, 0x17BA8 bytes). RAM code has a CHDK hook at 0x6B5714.
- Ghidra 12.2 project, ROM imported and analysed: `<ghidra-project>` (program PRIMARY.BIN).
  Headless decompile helper: `<work>\ghidra_dec.cmd <out.c> <addr>[:callers] ... range:<start>-<end>`
  (~1-2 min per run, batch many addresses per run).
- A previous, verified study of this firmware in the same style: `<work>\chip_research\REPORT.md`
  and its helpers `trace.py`, `verify.py` (A32 decoder, reference finder) — reuse them.
- CHDK source of this build (read-only, WSL): `<chdk-source>/` (platform/sx620hs/, core/, modules/);
  `platform/sx620hs/sub/100b/stubs_entry.S` has many firmware function addresses.
- Python 3 (`python -I`) with numpy.

## Known leads (string address in ROM)
- `ImgSyncHttpd_InitializeHTTPdAuth() failed`, `ImgSyncHttpd_RegistHTTPdReqHandler() failed`,
  `ImgSyncHttpd_StartHTTPd() failed` near ff183cef; `Content-Type: application/octet-stream`, `video/mp4` there.
- Generic HTTP server code: response formats near ff8f93df (`HTTP/1.1 %d %s`, `Server: %s`, `Content-Type: text/html`),
  method/status tables near ff8f8a37 (GET/POST/..., `<html><body>%s.</body></html>`), `<html><body>Not Found.</body></html>` ff55d9ac.
- `upnp` strings from ff55c32a (34 hits), `PTPIP` strings from ff02cccf (31 hits): smartphone/PC connection is
  probably PTP/IP + UPnP discovery.
- Firmware strings are referenced with PC-relative ADR (string right after the function), not literal pools.
- CHDK runs its own task (kbd/gui) and can call firmware functions (call_func_ptr, or C code in CHDK core).

## Questions to answer (with evidence: addresses, decompiled snippets)
1. Wi-Fi bring-up: which function/event starts the camera access-point mode (SSID, WPA2 password, channel), where
   the SSID/password are stored (RAM struct / settings), DHCP server in AP mode (address range, camera IP), DNS?
   Can CHDK start AP mode itself, or should the user start "connect to smartphone" from Canon's menu and CHDK
   act while the camera waits for the app?
2. ImgSyncHttpd: what it is used for, port, auth (digest realm/user/password source), request handler
   registration API (signature of RegistHTTPdReqHandler-like function, handler callback signature, how a handler
   writes headers/body, max body size / streaming), how to start/stop it, which task it runs in.
3. Generic socket API: DryOS socket/bind/listen/accept/send/recv equivalents (addresses, signatures) usable
   directly if the httpd is too restricted — enough to write a minimal HTTP server (and a tiny DNS responder for
   a captive portal) in CHDK C code.
4. File access from such a handler: CHDK already has open/read (stdio wrappers); note any locking issues with
   the camera's own file system use while Wi-Fi mode is active (e.g. Canon's image database/playback task).
5. Display while in Wi-Fi mode: does Canon's Wi-Fi UI keep the screen; can CHDK draw (bitmap overlay) a QR code
   then? Any known CHDK limitation in Wi-Fi mode.
6. A ranked, concrete plan for CHDK (RAM only): steps, firmware calls, task context, what could crash, how to
   back out (power off must always restore everything; nothing may be written to flash by our code — note if
   Canon's own Wi-Fi flow writes settings to flash by itself, e.g. connection history).
Say clearly what is confirmed by code and what is a guess. Rank options by confidence.

## Deliverable
`<work>\wifi_research\REPORT.md` (+ helper scripts / decompile outputs in that folder).
Factual, concise, addresses in hex.
