> Firmware analysis notes (static analysis of a ROM dump, SX620 HS 1.00B). The proposal in section 6,
> option 1, was later implemented in `core/gui.c` and confirmed on the camera: an identical copy of the
> Neutral cube changes nothing, a tinted cube changes both live view and the JPEG, and restoring the
> pointer brings Canon's table back. Measured: one cube unit = about 0.5 JPEG level (white ~ 510).

# SX620 HS 1.00B colour pipeline

**Best RAM-only target — the My Colors 3D LUT.** Live view and still development share a 10 × 10 × 10 RGB-to-luma/chroma table and an upload path. A fixed preset such as Neutral has a writable source-pointer slot at `0xE604`. Redirecting that one slot should let Canon rebuild both paths from a custom cube. This is a static proposal. No camera, USB, SD, network, firmware execution or device writes were used.

## 1. Table and encoding

Addresses are hexadecimal. The mode numbers below are decimal. Names follow the supplied propset 10 notes. `FF4AF8A4` calls `FF4AF1C0` at `FF4AF8D8`. It reads property descriptor 7 at `FF86D264` (ID `C3`, length 2) via `FF4AE794`, then writes the internal selector at `196788+70`. For modes 1–11 the ordinary mapping preserves the number. Off can select a scene effect instead. `FF31DEAC` applies further overrides, including selector 6 when context field `+5C` is 5.

| Mode | Case in FF31DA24 | RAM pointer slot | ROM cube | Result tag |
|---|---|---|---|---|
| 0 Off / fallback | FF31DDF8 | E5D8 | FF77FC40 | 00 |
| 1 Vivid | FF31DBC8 | E600 | FF7A0620 | 07 |
| 2 Neutral | FF31DBD4 | E604 | FF7A15C0 | 08 |
| 3 B/W | FF31DBE0 | E60C | FF7A3500 | 0A |
| 4 Sepia | FF31DBEC | E608 | FF7A2560 | 09 |
| 5 Positive Film | FF31DBBC | E5FC | FF78A820 | 01 |
| 11 Custom | FF31DC18 | built below | starts from FF77FC40 | 0B |

`FF31DA34` bounds the selector at `50` exclusive. The jump table starts at `FF31DA40`. The common tail at `FF31DE00` is equivalent to

```c
if (src) copy((void *)0x197994, src, 0xFA0);  // 006DBE04
if (tag_out) *tag_out = tag;
return (void *)0x197994;
```

A null source can leave stale data. Each linear cube is 1,000 little-endian 32-bit words, `FA0` bytes. `FF4B7F44` computes cell coordinates by dividing by 64 and uses strides 1, 10, 100. `FF31E4D4–FF31E67C` iterates three axes of ten, calls `FF4B7EA4` (weights 77, 151, 28 for R, G, B), and packs the result. `FF31E0E4` independently shows the signed shifts in the supplied decompile.

```text
i = r + 10*g + 100*b                 // each index 0..9
word = (old & 0xC0000000) | ((Y & 1023)<<20) | ((Cb & 1023)<<10) | (Cr & 1023)
```

Y is unsigned, both chroma fields are signed ten-bit two's complement. Preserve bits 31–30. Their meaning is unknown and they are zero in modes 0–10. **Axis and component interpretation is strongly supported.** Across all Off nodes, using RGB = 64 × indices, Y = 0.299R + 0.587G + 0.114B, Cb = (B−Y)/1.772 and Cr = (R−Y)/1.402 gives maximum absolute errors of 1.48, 0.795 and 0.777 counts. This is an approximate fit. Neutral greys in Off give Y = 0, 64, …, 576. All 1,000 B/W words have zero chroma. Sepia node 0 is `000FC40F` → (0, −15, +15). The grid extends beyond 8-bit white. Hardware interpolation and clipping remain unverified.

## 2. Custom colour, saturation and other effects

- `FF31DC18–FF31DC38` builds RGB/skin at `1998D4` via `FF4B8B2C`, contrast/saturation at `198934` via `FF4B85BC`, then composes them into `197994` via `FF4B82CC`. The composer samples the first cube, converts back to RGB, clamps coordinates to 0…575 and samples the second (`FF4B834C`, `FF4B840C`). All three buffers are `FA0` bytes.
- `FF4B8B2C` copies Off and reads signed bytes `BA/B9/B8/BB` for red/green/blue/skin. Four groups of four pointers begin at `E6C8/E6D8/E6E8/E6F8`, each ordered +2, +1, −1, −2. ROM starts at `FF78B7C0`, stride `640` per list. Each has 200 eight-byte slots `{u16 index, s16 dY, s16 dCb, s16 dCr}`, with 139–183 sorted entries then zero padding. `FF4B8CB8–FF4B8D48` matches indices and adds deltas with rotate/add operations. This proves selective colour adjustment. No separate angular hue wheel was identified.
- `FF4B85BC` reads signed contrast `42` and saturation `3E`. The −2/+2 pointer pairs are `E708/E70C` → `FF791BC0/FF792B60` and `E710/E714` → `FF793B00/FF794AA0`. ±1 uses `FF4B84A0` with weight `80` (halfway to the endpoint). Scratch cubes are `2081C0` and `209160`. Sharpness is read separately through descriptor 8 in `FF4AE804`.
- **MakeLiveCtrlContCGainEffectLut** starts at `FF4B86F4`, with ADR at `FF4B8708` to `FF4B88F4`. It reads signed property `16E`, switches on value + 6, and composes the same scratch cubes into the caller's output. −6 uses B/W, −5…−1 use saturation slots `E728…E718` descending, +1…+6 use `E72C…E740` ascending. Zero/default uses Off. No direct branch or pointer reference to this entry was found. Its use in normal live view is unproven.
- `FF0A68B8` belongs to the `ShootCol` path (`FF033118`). Events `BE/BF/C0` call `FF132C30/FF132C9C/FF132BA4` respectively. `FF31DFB8` updates sampled colours at `197988` and invokes `FF4B725C` or `FF4B74A4`. These events differ from preset property `C3`. `FF31E0E4` can also blend cubes into `19A874` over a six-step transition.

## 3. Hardware load

`FF1D2A5C(src)` copies `FA0` bytes to the cached linear cube `13F264`, then branches to `FF1D2958(src)`. This scatters words to `[89E4]` = `410521C0` (initialized by `FF1D2A24`, confirmed in data dump). For indices r,g,b and a = floor(r/5), d = floor(g/5), c = floor(b/5), the **word** offset is

```text
128*(a + 2*d + 4*c) + r%5 + 5*(g%5) + 25*(b%5) + a+d+c
```

This fills eight 128-word banks. All 24 holes match the explicit zero stores at `FF1D2C28` used by the alternate packer `FF1D2A80`. The ordinary scatter skips those holes. A linear copy into DMA RAM would scramble the colours.

`FF1D2B54` submits the already packed buffer. `FF1D2BD8` first repacks from `13F264`. `FF1D2B94(src)` packs directly and submits without refreshing the linear cache. All use `FF1DBBCC(FF1D294C, 0, [89E4], 1000, A)` (hex). `FF1DBB10` sets `C0F2201C` to `F` via `FF02C6C4`. The destination is **C0F20000**. `FF1D8950` programs source, destination and byte count at channel offsets `18/1C/20`, then `FF1D8A60` sets bit 0 at `+8`. Channel 1 is requested at `FF1DBC80`, giving base `C0A20000`. Completion uses `FF1DBBA4 → FF1D294C`, a wait on `[89E8]` with timeout `7D0`, and cleanup `FF1DBC64`.

## 4. Refresh and capture

**Confirmed preset refresh request.** Canon's `MyColChg` handler `FF032FE8` checks state, calls `FF0A14B0` at `FF033010`, then `FF0A2498` and `FF0A23B4`. `FF0A14B0` sets `[3C40]`. When `[3C3C]` is nonzero, `FF0A199C` calls **FF132368()** and clears the request. Otherwise it branches to `FF1329EC` (loads selector 0) and leaves the request pending.

1. `FF132368` skips state 1 at `[5E90]`, otherwise takes the synchronization object at `[E0D7C]` and ORs bit 0 into `[5EA0]`. Callback `FF131D04`, registered at `FF131F24–FF131F30`, queues message 2 with reason 1.
2. `GapSnd` task `FF131970` dispatches through `FF6AC9B4` to `FF131A58`. In states 2, 6 and 7 it calls `FF1326E8` with the fifth argument 1 for this reason. Reasons 2 and 4 suppress the cube rebuild. `FF31BA3C` gathers properties and, when enabled, calls `FF31DEAC → FF31DA24`, then `FF1D2A5C` at `FF31BB30`.
3. The live branch of `FF132770` sets `[5EA4]=1` at `FF1328B0`. Live-image processing (e.g. `FF13D348`) calls `FF132480`, which checks this flag, submits via `FF1D2B54` and clears it.

**Half-press evidence.** `ShtCon_PrepareCapture` (`FF06B7BC`) reaches `FF06B79C → FF03354C` (`PreCapt`) → `FF09A318 → FF09C804`. Message 0 reaches `CaptSeqTask` (`FF09CF8C`) → `FF09D900 → FF226968`. Depending on state, calls at `FF226BAC/B4` or `FF226D3C` enter `FF0A14D8` or `FF0A167C → FF0A1184`. These can consume the pending request and restart live processing via `FF04F678/FF04F698 → FF04EAAC/FF04EFEC → FF131F54 → FF1326E8` with rebuild enabled. This explains the observed refresh on preparation. The exact branch taken on a particular SW1 press is unknown. `FF22BA7C` alone is not established as a LUT loader.

**Still development.** `FF0E7BE8/FF0E7BF8` call `FF2F5FBC/FF2F5C58`. Example chain `FF2F605C → FF4A1F48 → FF1321AC` (call at `FF4A213C`). The latter sets up context 1 with a shot handle and calls `FF1326E8` with rebuild enabled. `FF4AE794` uses `FF0B0A44` for shot properties, versus `FF0B0544` or `FF0B0640` for other contexts. `FF132854` uploads immediately. Custom subsettings are read directly via `FF0B0544`. Some development branches skip setup. This does not establish coverage of every filter, movie mode or raw file.

## 5. Tone and matrix evidence

- **Probable piecewise tone/gamma parameters.** `FF31AE20 → FF316AA4 → FF4B0260` packs preset-dependent fields. The common index 1 record is `FF76EE3C` (`FF76EC60 + index*1DC`, 119 words). Two sets of 9 and 7 segments contain increasing output levels, coefficients and flags. Repacking them plus the intervening control word reproduces all 57 initial shadow words at `FF6C92E8`. The live packet is `P=[5E8C]` (snapshot `452A98`), curve area `P+64`. `FF1D2878` copies `E4` bytes to `S+80`, where `S=[89D4]` (snapshot `4044D860`). Exact transfer equations and independent RGB control remain unknown.
- **Matrix-related parameters.** `FF31CA38 → FF316C50` initializes `[E588]=196CF4` from `FF77E180` (`874` bytes). `FF31C414/FF31C4CC` build six `58`-byte records each at `197568/197778` with eight leading coefficients from source offsets `70/280`. `RegistColorMatrix` (`FF4F2D64 → FF4F2D2C → FF1325D8 → FF31CD88`) exports 15 words derived from offsets `B0…CC, 1F8, 210, 228`, including sign reversals. This is a diagnostic export. `FF31B420` skips normal calculation for B/W. Otherwise `FF31CA78` computes parameters and `FF31B264` encodes eight coefficients with 12-bit mantissas and range bits at `P+A1C`. `FF1D2794` copies them to `S+30`. A conventional nine-element RGB matrix layout is unconfirmed.
- **Shared Angel upload.** `FF1D2310` seeds S from `FF6C9268`. `FF1D22A8` packs 504 low halfwords into `410531C0`. `FF1D2900` submits `3F0` bytes to `C0F21000`. The coefficient and curve blocks therefore start at `C0F21018` and `C0F21040`.
- **Other nonlinear tables.** `FF31E498` uses two 289-entry u16 curves at `FF7CF620/FF7CF864`, gain at `19B814+414`, and `FF4B7EA4` to synthesize a cube. Unity gain `400` copies Off. `FF132574` stages and uploads it. `FF7CF420` is a 256-entry u16 histogram-related map read at `FF31E3DC`. No evidence ties `LCDGAMMAPARAMETER` or the `FixGammaFlag` diagnostic print at `FF1DF1AC` to a shared per-channel gamma RAM buffer.

## 6. Ranked CHDK proposal — untested

1. **Highest confidence, fixed preset.** In ordinary still live view with Neutral selected, build an aligned, persistent `FA0`-byte RAM cube. Start with a byte-identical copy of `FF7A15C0` to test plumbing. For a look, sample independent R/G/B curves and a chosen matrix at all grid nodes, convert to the packed output above, round and clamp without wrapping. Preserve headroom and the top bits. Publish the completed immutable buffer with one aligned pointer store to `E604` after verifying its original value. Use Canon's ordinary My Colors change or, in a compatible Canon shooting-control task while live view is stable, request `FF132368()`. Let GapSnd and live processing handle timing. Keep the slot installed through still development. Restore the original pointer and request another refresh before reclaiming storage once all readers have finished.
2. **Medium confidence, forced upload.** `FF132AB0(2)` takes the Lucky lock at `[5EB0]` when initialized, selects Neutral, stages and reloads via `FF1D2BD8`. Its callers include effect paths. Frame timing and coordination with GapSnd are unverified. A forced upload alone can be overwritten at capture.
3. **Low confidence, direct tone/matrix edits.** A synchronized modification before `FF1D2878/FF1D2794` would need to run on each rebuild in both contexts. Unknown scaling, scene changes and the shared shadow make this riskier than baking the transform into the cube.

Never submit from an interrupt or while holding Canon's locks. A wrong task, stale pointer, concurrent change, cache incoherence or stalled DMA can cause colour corruption, assertions or a crash. The request and upload paths block and use separate locks. Do not overwrite scratch buffers, hard-code snapshot heap pointers, patch flash or issue raw register writes.

## Reproduction

Boot loops at `FF02012C/FF02014C` use literals at `FF0201A0`. RAM code maps `FF912534 → 6B1000` for `32F2A` dumped bytes, data `FF8FA98C → 1900` for `17BA8`. Only code bytes `6B5714–6B571B` differ. The 93 pointer words `E5D8…E748` match ROM from `FF907664`. The WSL source path was inaccessible. Evidence comes from the three dumps and supplied decompile.

Run `python -I -B verify.py` for preset, sparse-list, bank and curve checks. `python -I -B trace.py d:ff1d2958:33 x:ff1d2a5c w:e5d0:60` shows A32 instructions, references and words. This partial decoder prints raw opcodes too. It cannot resolve arbitrary indirect calls.
