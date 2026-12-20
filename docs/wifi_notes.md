# SX620 HS 1.00B · Wi-Fi photo page: firmware notes

Static analysis of the 1.00B firmware dump (brief: [ai_prompts/codex_wifi_research.md](ai_prompts/codex_wifi_research.md)),
then checked by disassembly and on the camera (read-only logging while Canon's smartphone screen was open).
Only addresses and behaviour are listed here; no firmware code is reproduced.

## Canon's access point ("connect to smartphone" → "add a device")

| What | Where | Checked |
|---|---|---|
| Wi-Fi service initialised | `[0x6BD8] == 1` | camera log |
| connection context pointer | `[0x6BDC]` (= `0x10C3D0`) | camera log |
| state, device type | `ctx[0]`: 6 = AP up, waiting for the phone app; `ctx[0x0C]`: 1 = smartphone | camera log |
| access point up / DHCP server up | `[0x6D04] == 1`, `[0x6B98] == 1` | camera log |
| SSID and password shown on screen | `0x1E2CF1`, `0x1E2D12` (strings) | camera log; a new random pair for every "add a device" |
| camera address | 192.168.0.1/24, DHCP pool .2–.33, router and DNS = 192.168.0.1 | strings at `0xFF179728…` |

Canon keeps the access point up for about one minute while it waits for its app; the phone can join it and use other
services meanwhile. Canon saves its own connection history only after its app connects (state 7), which the photo page
never does.

## Socket functions used (ROM wrappers branch into RAM code)

| Call | Address |
|---|---|
| `socket(1, 1 TCP / 2 UDP, 0)` | `0xFF4833D8` |
| `close(fd)` | `0xFF4833DC` |
| `bind(fd, sa8, 8)` — sa8 = `{0, 1, port BE, IPv4}` | `0xFF4833E8` |
| `listen(fd, n)` | `0xFF4833EC` |
| `accept(fd, sa8, &len)` | `0xFF4833F0` |
| `send(fd, buf, n, 0)` | `0xFF4833F4` |
| `recv(fd, buf, n, 0)` | `0xFF48341C` |
| `recvfrom(fd, buf, n, 0, sa8, &len)` | `0x006C1BB4` |
| `sendto(fd, buf, n, 0, sa8, 8)` | `0x006C1DE8` |
| `shutdown(fd, how)` | `0x006C23A4` |
| `select(nfds, rd[3], wr[3], ex[3], {sec, usec})` (max 80 fds) | `0xFF2E93F0` |
| wait for one fd: `(fd, 'R' or 'W', ms)` → 1 ready / 0 timeout | `0xFF5D1BD8` |
| `errno` pointer | `0xFF0233E0` |

Canon's own listener (`0xFF5D1CC0`) and DHCP code (`0xFF5BDFD0`, `0xFF5BE180`) use the same calls with these arguments.

## Screen

The bitmap overlay has two buffers (`bitmap_buffer[]` at `0x41D0`: `0x40711000`, `0x40750480`, 960 × 270 bytes each).
Canon's Wi-Fi screen keeps swapping them, so a QR code drawn into one buffer flickers. `wifisrv.c` writes every QR
pixel into both buffers.

## What `core/wifisrv.c` does

- polls the state above every 300 ms; nothing happens outside state 6
- draws two QR codes (`WIFI:T:WPA;S:<ssid>;P:<password>;;` and `http://192.168.0.1/`), encoder in `core/qr.c`
- HTTP on ports 80 and 8080: the page (`wifi/page.html`), `/t/N` the EXIF thumbnail, `/p/N` the photo, `/d/N` download
- DNS on port 53 answers every A query with 192.168.0.1; HTTP requests for any other host get a redirect, so phones
  open the page by themselves after joining (captive portal)
- connections wait in a list until their request arrives (browsers open idle spare connections), data is sent in
  1460-byte pieces so a phone that disappears cannot block the camera for more than 5 s
- everything is closed and freed when the state changes; no file is written, no Canon memory is written
