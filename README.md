# Canon PowerShot SX620 HS 胶片模拟 + 无 App 传照片 / Film simulation + app-free photo transfer (CHDK)

[中文](#中文) · [English](#english)

![Live view with different films](docs/img/live_view_films.jpg)

## 中文

给佳能 PowerShot SX620 HS（固件 1.00B）做的 CHDK 胶片滤镜。富士、理光风格的胶片**直接换掉相机芯片里的调色表**，所以取景画面实时就是胶片的颜色，拍出来的照片也一样，不用后期。

**不改固件。** 所有改动都只在内存里进行，关机即恢复佳能原样。CHDK 从 SD 卡启动，拔掉卡就是原厂相机。

### 能做什么

- 拍照时按 **ALT**，再用 **左 / 右** 键切换胶片，屏幕左上角显示胶卷图标和胶片名，切换时取景画面马上变色。
- 16 种芯片调色表胶片：
  - **富士：** CLASNEG（经典负片）、NOSTALG（怀旧负片）、BLEACH（漂白）、ASTIA、CHROME（Classic Chrome）、ETERNA、PRONEGHI、PRONEGST、REALA、VELVIA
  - **理光：** RPOSI（正片）、RNEGA（负片）、RRETRO（复古）、RBLEACH（漂白）、RCROSS（交叉冲洗）、RVIVID（鲜艳）
- 另有 6 种在 RAW 上调曲线的胶片：ACROS、HICONBW、WARM、COOL、GREEN、FADE。它们还可以加颗粒、暗角。

![Classic Neg check](docs/img/classic_neg_check.jpg)

上排是照片，下排是取景画面；每排从左到右是：原片、真正的经典负片（富士转换表）、相机实拍。和目标的色差：照片 2.65，取景 1.65（ΔE，低于 3 肉眼难辨）。

### 手机扫码传照片（不用 App）

![Phone page](docs/img/wifi_page.jpg)

在相机上进入 **连接智能手机 → 添加设备**，屏幕上会多出两个二维码：

1. 用手机相机扫 **1 号码**，手机自动连上相机的 Wi-Fi，并自动弹出照片网页。
2. 如果没有弹出，再扫 **2 号码**（或在浏览器里输入 `192.168.0.1`）。

网页是手机界面：按日期分组，点照片看大图，左右滑动翻页；点右上角的勾进入选择模式，可以整天全选，底部一个大按钮下载。安卓直接下载到手机；苹果手机长按大图选"存储到照片"。所有尺寸按屏幕宽度计算，在把网页当电脑网页显示的浏览器里也一样大。设计参照开源相册 [Immich](https://github.com/immich-app/immich)（按日期排列、选择栏）和 [PhotoSwipe](https://github.com/dimsemenov/PhotoSwipe)（看大图），代码是自己写的。

原理：借用佳能自己开出来的热点（等待手机 App 连接的那一分钟），CHDK 在相机里开一个小网页服务器和 DNS，只读 SD 卡上的照片，不写任何文件，也不改佳能的内存。详见 [docs/wifi_notes.md](docs/wifi_notes.md)。网页源文件和电脑上的模拟测试在 [wifi/](wifi/)。

### AI 提示词

这个项目是和 AI 编码助手一起做的，用过的提示词和固件分析任务说明见 [docs/ai_prompts/](docs/ai_prompts/)。

### 原理

1. **芯片调色表。** 静态分析固件后发现，"我的色彩"用的是一张 10×10×10 的 RGB→YCbCr 三维表，取景和成片都经过它。RAM 中 `0xE604` 处保存的是"中性"那张表的地址。CHDK 把 `NAME.CUB` 读进自己的内存，把这个地址指向它；胶片设定里把"我的色彩"切到"中性"后，佳能自己就会把新表送进硬件。详见 [docs/firmware_colour_table_notes.md](docs/firmware_colour_table_notes.md)。
   - 程序只在该地址仍是佳能原值（`0xFF7A15C0`）或我们自己的表时才写入，否则什么也不做。
   - 两块缓冲区轮流使用，从不改写正在被读取的那张。
   - 关掉胶片后，地址恢复原值。

   ![Table swap test](docs/img/table_swap_test.jpg)

   左：佳能"中性"；中：换上一模一样的表（没有变化）；右：换上冷色测试表（取景和照片都变蓝）。
2. **12 位 RAW 曲线模块**（`modules/curves.c`）。官方 curves 模块只支持 10 位传感器，这里换成了 12 位版本，做颗粒、暗角和 RAW 曲线。新的版本 2 格式按每张照片的白平衡工作，换灯光后效果不变。
3. **胶片颜色来源**（不随仓库分发，`tools/get_sources.py` 会自动下载）：
   - [abpy/FujifilmCameraProfiles](https://github.com/abpy/FujifilmCameraProfiles)（CC BY-NC-SA 4.0）：Provia → Classic Neg / Nostalgic Neg / Bleach Bypass 三维 LUT
   - [bastibe/Darktable-Film-Simulation-Panel](https://github.com/bastibe/Darktable-Film-Simulation-Panel)：富士、理光 darktable 样式。按"样式 ∘ 基准样式⁻¹"换算，和 abpy 的三个 LUT 对比，ΔE 在 2.0–2.9 之间。

### 制作与安装

```
python -I tools/get_sources.py           # 下载胶片颜色来源
python -I tools/make_looks.py looks      # 生成 16 种调色表胶片 (.FLM + .CUB)
python -I tools/make_profiles.py curves  # 生成 RAW 曲线胶片
```

CHDK 部分：基于 [dediardiansyah/chdk-lut3d](https://github.com/dediardiansyah/chdk-lut3d) 提交 `3631966`（CHDK 1.6.1-6355），打上 `chdk/sx620hs-film.patch`（胶片 + Wi-Fi；这个补丁也去掉了它的 lut3d 模块；改过的文件也单独放在 `chdk/files/`），然后编译：

```
make PLATFORM=sx620hs PLATFORMSUB=100b fir
```

把 `DISKBOOT.BIN` 和 `CHDK/` 复制到已经能启动 CHDK 的 SD 卡，胶片文件放进 `CHDK/CURVES/`。只在 P 档有效（AUTO 档下佳能会关掉"我的色彩"）。

### 注意

- 只针对 SX620 HS 固件 1.00B，内存地址是这台机器专用的，不要用在别的机型或固件上。
- 选用调色表胶片时，"我的色彩 → 中性"会被胶片的表替代；关掉胶片后恢复。
- 风险自负。整个过程不写闪存，但内存地址写错可能导致死机，拔电池重开即可。

### 关于理光 CX3

这个项目最初想在理光 CX3 上做（见 [ricoh-cx3-custom-firmware](https://github.com/wuodmm-star/ricoh-cx3-custom-firmware)）。但那台 CX3 在刷写自制固件时变砖了，至今没能救回，很遗憾。所以这次在 SX620 上定下规矩：**不改固件，只动内存，不冒变砖风险。**

## English

CHDK film looks for the Canon PowerShot SX620 HS (firmware 1.00B). The Fujifilm- and Ricoh-style films **replace the camera's own colour table in RAM**, so the live view shows the look in real time and the JPEG gets it straight out of the camera.

**No firmware is modified.** Everything happens in RAM and is gone at power-off. CHDK boots from the SD card.

- **ALT**, then **LEFT / RIGHT** picks a film. A film canister icon and the film name are shown on screen.
- **16 colour-table films** (Fuji: CLASNEG NOSTALG BLEACH ASTIA CHROME ETERNA PRONEGHI PRONEGST REALA VELVIA; Ricoh: RPOSI RNEGA RRETRO RBLEACH RCROSS RVIVID) plus 6 RAW-curve films with grain and vignette.
- **How the table swap works.** My Colors uses a 10×10×10 RGB→YCbCr cube for both live view and still development. The pointer to the "Neutral" cube is at RAM `0xE604`. CHDK loads `NAME.CUB` into its own memory and points the slot at it, but only if the slot still holds Canon's value (`0xFF7A15C0`) or ours. It double-buffers the table and restores the pointer when the film is turned off. The film selects My Colors = Neutral. See [docs/firmware_colour_table_notes.md](docs/firmware_colour_table_notes.md).
- **12-bit RAW curves module** (`modules/curves.c`) replaces the 10-bit-only stock module. Format v2 works on white-balanced values.
- **Look sources** are downloaded by `tools/get_sources.py` and not redistributed: abpy/FujifilmCameraProfiles (CC BY-NC-SA 4.0) and bastibe/Darktable-Film-Simulation-Panel.
- **App-free photo transfer over Wi-Fi.** In *Connect to smartphone → Add a device* the camera shows two QR codes: code 1 joins the camera's Wi-Fi (the photo page then opens by itself through a captive-portal DNS), code 2 opens `http://192.168.0.1/`. A phone-first page (date-grouped timeline and selection bar modelled on Immich, viewer modelled on PhotoSwipe; own code) shows thumbnails from the JPEG EXIF previews and downloads originals (Android) or offers "Save to Photos" (iPhone). It reuses Canon's own access point, reads the SD card only and writes nothing. Notes: [docs/wifi_notes.md](docs/wifi_notes.md); page source and a PC test build: [wifi/](wifi/).
- **AI prompts.** The project was built with AI coding agents; the prompts and the firmware-analysis briefs are in [docs/ai_prompts/](docs/ai_prompts/).
- **Build:** apply `chdk/sx620hs-film.patch` to dediardiansyah/chdk-lut3d @ `3631966` (CHDK 1.6.1-6355), then `make PLATFORM=sx620hs PLATFORMSUB=100b fir`.
- **SX620 HS 1.00B only.** The addresses are specific to this firmware. Use at your own risk.

The project started on a Ricoh CX3, which was bricked by a custom firmware flash. Sadly it is still dead. Hence the rule here: RAM only, never touch the firmware.

License: GPL v2 (as CHDK).
