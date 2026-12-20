#!/bin/bash
cd "$(dirname "$0")"
C=../chdk/files/core   # wifisrv.c, qr.c, qr.h, page_html.h
rm -f WIFI_ON STOP DUMP scr*.pgm
gcc -O2 -Wall -Wno-unused-function -DWIFISRV_PC -o wifisrv_pctest wifisrv_pctest.c $C/wifisrv.c $C/qr.c -I. -I$C -lpthread 2>&1 | grep -v "stringop\|note:\|res\[degree\|~~\|\^\|In function\|inlined" ; [ -x wifisrv_pctest ] || exit 1
./wifisrv_pctest > pctest2.out &
P=$!
sleep 1
echo "== before Wi-Fi: port closed?"; curl -s -m 2 -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/
touch WIFI_ON; sleep 2
echo "== page"; curl -s -m 5 -H "Host: 192.168.0.1" http://127.0.0.1:8081/ > page.html; grep -o "照片 [0-9]*" page.html; grep -o '<a href="/p/[0-9]*">' page.html | head -3; wc -c page.html
echo "== thumbs"; for i in 0 1 2 3 4 5 6 7 8 9 10 11; do curl -s -m 5 -H "Host: 192.168.0.1" -o th$i.jpg -w "%{http_code} %{size_download} " http://127.0.0.1:8081/t/$i; done; echo
echo "== full + download"; curl -s -m 20 -H "Host: 192.168.0.1:8080" -o full0.jpg -w "%{http_code} %{size_download}\n" http://127.0.0.1:8080/p/0; curl -s -m 20 -D - -o /dev/null -H "Host: 192.168.0.1" http://127.0.0.1:8081/d/3 | tr -d '\r' | grep -i "disposition\|length"
echo "== portal probes"; curl -s -m 5 -D - -o /dev/null -H "Host: captive.apple.com" http://127.0.0.1:8081/hotspot-detect.html | tr -d '\r' | head -2; curl -s -m 5 -o /dev/null -w "%{http_code} -> %{redirect_url}\n" -H "Host: connectivitycheck.gstatic.com" http://127.0.0.1:8081/generate_204
echo "== no Host header (HTTP/1.0)"; printf 'GET / HTTP/1.0\r\n\r\n' | timeout 3 nc -q2 127.0.0.1 8080 | head -1
echo "== bad ids"; for u in /t/99999 /p/-1 /d/abc /../../etc/passwd /t/; do curl -s -m 5 -o /dev/null -w "$u %{http_code}\n" -H "Host: 192.168.0.1" "http://127.0.0.1:8081$u"; done
echo "== DNS"; python3 - <<'PY'
import socket, struct
def q(name, t=1):
    s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(2)
    qn=b''.join(bytes([len(p)])+p.encode() for p in name.split('.'))+b'\0'
    s.sendto(struct.pack('>HHHHHH',0x1234,0x0100,1,0,0,0)+qn+struct.pack('>HH',t,1),('127.0.0.1',5353))
    r=s.recv(512); an=struct.unpack('>H',r[6:8])[0]
    return hex(struct.unpack('>H',r[:2])[0]), hex(struct.unpack('>H',r[2:4])[0]), an, '.'.join(map(str,r[-4:])) if an else '-'
print('A captive.apple.com', q('captive.apple.com'))
print('A connectivitycheck.gstatic.com', q('connectivitycheck.gstatic.com'))
print('AAAA www.qq.com', q('www.qq.com',28))
PY
touch DUMP; sleep 1
rm WIFI_ON; sleep 1.5
echo "== after Wi-Fi off: port closed?"; curl -s -m 2 -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/
touch WIFI_ON; sleep 2
echo "== re-entry"; curl -s -m 5 -H "Host: 192.168.0.1" http://127.0.0.1:8081/ | grep -o "照片 [0-9]*"
touch STOP; wait $P; cat pctest2.out
