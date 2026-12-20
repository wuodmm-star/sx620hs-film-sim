# Wi-Fi photo page: source and PC test

- `page.html` — the phone page. `python make_page.py` turns it into `../chdk/files/core/page_html.h` (the server inserts the photo list at `/*LIST*/`).
- `wifisrv_pc.h`, `wifisrv_pctest.c` — build `core/wifisrv.c` on Linux/WSL with POSIX sockets instead of the camera's (ports 80 → 8081, 53 → 5353, SD card → `./sd`, two fake screen buffers).
- `pctest2.sh` — automatic test: page, thumbnails, full photo and download checksums, captive-portal redirects, DNS answers, bad requests, Wi-Fi off/on.
- `serve_pc.sh` + `phone_test.py` — keep the server running and drive headless Chrome as an Android phone, an iPhone, the iPhone captive-portal window, or a browser that ignores the viewport (`desk`); screenshots go to `phone_shots_<mode>/`.
- `qr_test.c` — QR encoder test.

Put some camera JPEGs into `sd/DCIM/100CANON/` first (not in the repository).
