#!/bin/bash
cd "$(dirname "$0")"
C=../chdk/files/core   # wifisrv.c, qr.c, qr.h, page_html.h
rm -f WIFI_ON STOP DUMP
gcc -O2 -Wall -Wno-unused-function -Wno-format-overflow -Wno-stringop-overflow -DWIFISRV_PC -o wifisrv_pctest wifisrv_pctest.c $C/wifisrv.c $C/qr.c -I. -I$C -lpthread || exit 1
touch WIFI_ON
exec ./wifisrv_pctest > serve_pc.out
