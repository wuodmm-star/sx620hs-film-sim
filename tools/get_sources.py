"""Download the film-look sources used by make_looks.py (they are not redistributed here).

  abpy/FujifilmCameraProfiles (CC BY-NC-SA 4.0): Provia -> Classic Neg / Nostalgic Neg / Bleach Bypass, sRGB .cube
  bastibe/Darktable-Film-Simulation-Panel: Fuji and Ricoh darktable styles

usage: python -I get_sources.py     (writes tools/dl_classicneg and tools/dl_looks)
"""
import os, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
A = 'https://raw.githubusercontent.com/abpy/FujifilmCameraProfiles/master/provia%20conversion%20luts/'
B = 'https://raw.githubusercontent.com/bastibe/Darktable-Film-Simulation-Panel/master/styles/'
FILES = [('dl_classicneg', A, 'Provia to Classic Neg sRGB.cube', 'provia_to_classicneg_srgb.cube'),
         ('dl_looks', A, 'Provia to Nostalgic Neg sRGB.cube', 'provia_to_nostalgicneg_srgb.cube'),
         ('dl_looks', A, 'Provia to Bleach Bypass sRGB.cube', 'provia_to_bleachbypass_srgb.cube')]
for n in ['Fuji_Astia', 'Fuji_Classic Chrome', 'Fuji_Classic Neg', 'Fuji_Eterna', 'Fuji_Pro Neg High',
          'Fuji_Pro Neg Std', 'Fuji_Provia', 'Fuji_Reala Ace', 'Fuji_Velvia', 'Ricoh_Standard',
          'Ricoh_Positive Film', 'Ricoh_Negative Film', 'Ricoh_Retro', 'Ricoh_Bleach Bypass',
          'Ricoh_Cross Processing', 'Ricoh_Vivid']:
    FILES.append(('dl_looks', B, n + '.dtstyle', n + '.dtstyle'))

for folder, base, remote, local in FILES:
    d = os.path.join(HERE, folder); os.makedirs(d, exist_ok=True)
    out = os.path.join(d, local)
    if os.path.exists(out): continue
    print('get', remote)
    urllib.request.urlretrieve(base + urllib.parse.quote(remote), out)
