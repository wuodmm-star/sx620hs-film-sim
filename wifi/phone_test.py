# Drive headless Chrome as a phone (390x844, touch) against the PC test server:
# screenshots of the grid, select mode and viewer; download 3 selected photos and check them.
import json, subprocess, sys, time, base64, os, shutil, hashlib, glob, urllib.request
import websocket

URL = sys.argv[1]
MODE = sys.argv[2] if len(sys.argv) > 2 else 'iphone'
UAS = {'iphone': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1',
       'cna': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148',
       'desk': 'Mozilla/5.0 (Linux; Android 14; V2309A) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36',
       'android': 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36'}
OUT = os.path.abspath('phone_shots_' + MODE); DL = os.path.abspath('phone_dl')
for d in (OUT, DL):
    shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
prof = os.path.abspath('chrome_prof'); shutil.rmtree(prof, ignore_errors=True)
chrome = r'C:\Program Files\Google\Chrome\Application\chrome.exe'
p = subprocess.Popen([chrome, '--headless=new', '--remote-debugging-port=9333', '--user-data-dir=' + prof,
                      '--no-first-run', '--disable-extensions', 'about:blank'])
for _ in range(50):
    try:
        tabs = json.load(urllib.request.urlopen('http://127.0.0.1:9333/json')); break
    except Exception: time.sleep(0.2)
ws = websocket.create_connection([t for t in tabs if t['type'] == 'page'][0]['webSocketDebuggerUrl'], suppress_origin=True)
mid = 0
def cdp(method, **params):
    global mid; mid += 1
    ws.send(json.dumps({'id': mid, 'method': method, 'params': params}))
    while True:
        m = json.loads(ws.recv())
        if m.get('id') == mid: return m.get('result', m.get('error'))
def js(expr):
    r = cdp('Runtime.evaluate', expression=expr, awaitPromise=True, returnByValue=True)
    return r.get('result', {}).get('value')
def shot(name):
    d = cdp('Page.captureScreenshot', format='png')['data']
    open(os.path.join(OUT, name), 'wb').write(base64.b64decode(d))
def tap(sel, idx=0):
    r = js(f"(function(){{var e=document.querySelectorAll('{sel}')[{idx}];var b=e.getBoundingClientRect();return [b.x+b.width/2,b.y+b.height/2]}})()")
    x, y = r
    cdp('Input.dispatchTouchEvent', type='touchStart', touchPoints=[{'x': x, 'y': y}])
    cdp('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[])
    time.sleep(0.3)

if MODE == 'desk':
    cdp('Emulation.setDeviceMetricsOverride', width=980, height=2120, deviceScaleFactor=1, mobile=False)
else:
    cdp('Emulation.setDeviceMetricsOverride', width=390, height=844, deviceScaleFactor=2, mobile=True)
cdp('Emulation.setTouchEmulationEnabled', enabled=True, maxTouchPoints=5)
cdp('Emulation.setUserAgentOverride', userAgent=UAS[MODE], platform='iPhone' if MODE != 'android' else 'Linux armv8l')
cdp('Browser.setDownloadBehavior', behavior='allow', downloadPath=DL)
cdp('Page.enable'); cdp('Runtime.enable')
cdp('Page.navigate', url=URL); time.sleep(4)
print('days:', js("[].map.call(document.querySelectorAll('.day'),function(d){return d.textContent}).join(' | ')"))
print('count label:', js("document.getElementById('c').textContent"), '| tiles:', js("document.querySelectorAll('.t').length"),
      '| thumbs loaded:', js("[].filter.call(document.querySelectorAll('.t img'),function(i){return i.complete&&i.naturalWidth>0}).length"))
shot('1_grid.png')
for _ in range(40):
    n=js("document.querySelectorAll('.t[data-hq]').length")
    if n and n>=6: break
    time.sleep(1)
print('sharpened tiles:', js("document.querySelectorAll('.t[data-hq]').length"), 'in', _+1, 's')
shot('1b_grid_sharp.png')
tap('#bs'); tap('.t', 0); tap('.t', 2); tap('.t', 4)
print('select mode:', js("document.body.className"), '| bar:', js("document.getElementById('n').textContent"), '|', js("document.getElementById('bd').textContent"))
shot('2_selected.png')
print('warning banner shown:', js("getComputedStyle(document.querySelector('.warn')).display!='none'"), '| tip:', js("document.getElementById('tp').textContent"))
if MODE in ('android', 'desk'):
    tap('#bd'); time.sleep(1.0); shot('3_downloading.png')
    for _ in range(60):
        if js("document.getElementById('m').textContent").startswith('完成'): break
        time.sleep(0.5)
    print('message:', js("document.getElementById('m').textContent")); time.sleep(1.5)
    names = js("[0,2,4].map(function(i){return P[i][0]})")
    got = sorted(f for f in os.listdir(DL) if f.upper().endswith('.JPG')); print('downloaded:', got, 'expected', sorted(names))
    sd = {os.path.basename(f): f for f in glob.glob('sd/DCIM/*/*.JPG')}
    for f in got:
        print('  ', f, 'identical:', hashlib.md5(open(os.path.join(DL, f), 'rb').read()).hexdigest() == hashlib.md5(open(sd[f], 'rb').read()).hexdigest())
else:
    tap('#bd'); time.sleep(6)
    print('save view open:', js("document.getElementById('sv').className"), '| figures:', js("document.querySelectorAll('#sl figure').length"),
          '| loaded:', js("[].filter.call(document.querySelectorAll('#sl img'),function(i){return i.naturalWidth>0}).length"),
          '| file links:', js("[].map.call(document.querySelectorAll('#sl a'),function(a){return a.getAttribute('href')}).join(' ')"))
    shot('3_saveview.png')
    tap('#sx')
tap('#bx')                                              # leave select mode
tap('.t', 1); time.sleep(3)
print('viewer open:', js("document.getElementById('v').className"), js("document.getElementById('vt').textContent"),
      '| image loaded:', js("document.getElementById('vi').naturalWidth"))
shot('4_viewer.png')
cdp('Input.dispatchTouchEvent', type='touchStart', touchPoints=[{'x': 300, 'y': 400}])
cdp('Input.dispatchTouchEvent', type='touchMove', touchPoints=[{'x': 120, 'y': 400}])
cdp('Input.dispatchTouchEvent', type='touchEnd', touchPoints=[]); time.sleep(0.5)
print('after swipe left:', js("document.getElementById('vt').textContent"), '(expected', js("(3)+' / '+T"), ')')
ws.close()
subprocess.run(['taskkill', '/PID', str(p.pid), '/T', '/F'], capture_output=True)
