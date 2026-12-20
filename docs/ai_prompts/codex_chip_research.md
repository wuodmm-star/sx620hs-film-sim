# Task: find the Canon SX620 HS image-processing colour tables (static firmware research only)

## Goal
The camera is a Canon PowerShot SX620 HS (DIGIC 4+, ARM946E-S, little-endian, firmware 1.00B), running
CHDK 1.6.1. We want film looks (e.g. Fujifilm "Classic Neg") to show **in the live view** as well as in the
photo. Canon's own colour features (My Colors: Sepia, B/W, Positive Film, Custom Color; creative filters
like Toy Camera / Monochrome / Fisheye) already change the live view, so the image-processing hardware
must get its tone curve / gamma LUT / colour matrix / colour-effect tables from the firmware.

Find out **where those tables are and how the firmware loads them into the hardware**, so that CHDK code
could later replace them **in RAM only** (never flash) for both live view and capture.

## HARD RULES
- **Do NOT touch the camera.** It may be connected by USB. Never run chdkptp.exe or any tool that talks to
  USB/PTP, never read or write the SD card, never run anything under `<work>\tools\chdkptp`.
- Static analysis of the files below only. Do not modify or delete any existing file anywhere. Write your
  own files only inside `<work>\chip_research\` (Ghidra may update its project in
  `<ghidra-project>` and write `<work>\ghidra_dec.log`, that is fine).
- No downloads, no network.

## Material
- `<work>\live\rom_live.bin` — 16 MB ROM read from the live camera, base 0xFF000000.
- `<work>\live\ramcode_live.bin` (208682 B) and `data_live.bin` (97192 B) — RAM code
  and initialised data copied from ROM at boot (find their load addresses from the boot code / CHDK
  stubs; RAM code contains a CHDK hook at 0x6B5714).
- Ghidra 12.2 project with the ROM already imported and analysed: `<ghidra-project>` (program PRIMARY.BIN).
  Headless decompile helper: `<work>\ghidra_dec.cmd <out.c> <addr>[:callers] ... range:<start>-<end>`
  (script `ghidra_scripts\SXDecomp.java`; one run takes ~1-2 min, batch many addresses per run).
  JAVA_HOME is set inside the .cmd.
- Example decompiles already made: `<work>\dec_mycolor.c` (My Colors code).
- CHDK source for this camera (read-only, WSL): `<chdk-source>/platform\sx620hs\`
  (stubs_entry.S has many firmware function addresses; `sub\100b\` has boot/capt_seq code).
- Python 3 (`python -I`) with numpy is available.

## What is known so far
- Firmware strings are referenced with PC-relative ADR (string placed right after the function), not
  literal pools: a file-name string like "SsMyColor.c" sits at the end of the functions that use it.
- `FUN_ff0a68b8` (uses "SsMyColor.c"): handles events 0xBE/0xBF/0xC0, calls FUN_ff132c30 / ff132c9c /
  ff132ba4, then FUN_ff0a167c, FUN_ff22ba7c (near "SsWbCtrl.c"), FUN_ff22b888. Likely the path that
  pushes My Colors / white balance into the engine.
- Interesting strings (address of string): "MakeLiveCtrlContCGainEffectLut" ff4b88f6, "LutFilter = %d" ff1b6a7c,
  "ToyCamYuv.c" ff379804, "YuvColor.c" ff3b873c, "RegistColorMatrix" ff8f7af6, "COLORMATRIX" ff8f8777,
  "LCDGAMMAPARAMETER" ff8ec791, "FixGammaFlag" ff1df48c, "SelectColorEffectMenu.c" ff275d1c,
  "TemplateEffect/SpecialEffect/NoiseEffect = %d" ff1b5d80.., "MiniatureParam.c" ff361600, "FishEye.c" ff36b268.
- Property cases (propset 10): 195 My Colors mode (0 off, 1 vivid, 2 neutral, 3 B/W, 4 sepia, 5 positive,
  ... 11 custom), 62 saturation, 66 contrast, 184/185/186 blue/green/red, 187 skin, 236 sharpness, 281 WB mode,
  282 WB gains. Setting them with SetPropertyCase does not change the live view until the next half-press
  (then it does), so a "refresh" function is called on half-press.
- DIGIC hardware registers are in the 0xC0xxxxxx range (e.g. 0xC0F0xxxx image pipeline). Tables are often
  copied into hardware by loops writing to such registers, or set up as DMA from RAM.

## Deliverable
Write `<work>\chip_research\REPORT.md` (and any helper scripts / decompile outputs
in that folder) with:
1. Which tables exist (tone curve / gamma, colour matrix, saturation/hue, colour-effect LUTs, "CGainEffectLut"),
   their size and format, and where they are: ROM address of the default data, RAM buffer address, and the
   functions that build/load them — with evidence (decompiled snippets, addresses).
2. How My Colors (sepia / B&W / positive / custom) selects or modifies them, and which function re-applies
   them to the live view (the half-press refresh).
3. A concrete proposal for how CHDK code (running on the camera, RAM only) could install its own tone curve
   (per channel if possible) and/or colour matrix for live view and capture: which pointer/buffer to change,
   which function to call to re-apply, from which task context, and what could go wrong (crash, asserts).
   Say clearly what is confirmed by code and what is a guess. Rank options by confidence.
4. Anything that shows a 3D LUT or per-hue adjustment exists (or that it does not).
Keep the report factual and concise; addresses in hex.
