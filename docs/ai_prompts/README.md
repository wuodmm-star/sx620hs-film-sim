# AI 提示词 / AI prompts

这个项目是和 AI 一起做的：对话里提需求、拍板、在真机上测试的是人；写代码、做固件静态分析、在电脑上模拟测试的是 AI。下面是用过的提示词，照着用可以复现同样的工作流程。

This project was built together with AI coding agents. A person gave the requests, made the decisions and tested on the real camera; the agents wrote the code, analysed the firmware statically and tested everything in emulators and PC builds first. The prompts are below.

## 工作方式 / How the work was split

- **对话里的编码助手**（Claude Code）：写 CHDK 代码、颜色拟合工具、网页；用 ARM 模拟器（unicorn）和电脑版程序先测，再上相机。
- **固件静态分析**（Codex，后台运行）：只读固件转储文件，写分析报告；报告里的关键结论再由编码助手对照转储文件逐条核对后才使用。任务说明见本目录：
  - [codex_chip_research.md](codex_chip_research.md)：找"我的色彩"用的芯片调色表
  - [codex_wifi_research.md](codex_wifi_research.md)：找相机 Wi-Fi 热点、DHCP、网络函数

## 一直遵守的规矩 / Standing rules given to the agents

```
不得有变砖风险。
可以，开始做，不能改写固件，不能变砖。
```

由此定下：只改内存、只往 SD 卡写文件；任何写相机内存的操作先说明风险、等人同意；固件分析只读转储文件，不碰相机。
(Never risk a brick: RAM only, files on the SD card only, no firmware or flash writes; every camera-memory write is announced with its risk and waits for a yes; firmware analysis works on dump files only.)

## 对话中的提示词（按时间顺序，原话）/ Prompts in order (verbatim, Chinese)

### 胶片滤镜 / Film looks

1. 这个相机没有滤镜选择吗
2. 做滤镜怎么加入进去
3. 拍照时直接选滤镜
4. 我希望能切换不同的胶片的时候，实时显示不同的色调
5. 把富士，理光的胶片模拟加进
6. 我需要经典负片，你派一个 agent 拿机器学习调整颜色从别人的图调取颜色，模仿
7. 就不改这个相机调色方式？
8. 接着研究改芯片调色表 交给codex
9. 1，2把富士理光的胶片都改成芯片调色表
10. 然后开源，GitHub

### Wi-Fi 传照片 / Wi-Fi photo transfer

1. 现在能不能让wifi连接任意一个手机传输照片不用app
2. 可以，交给codex研究，然后个二维码，自动扫面连接传输
3. 为什么二维码会闪烁
4. 为什么不能是一个二维码办成全部
5. 适合手机的页面，然后，有专门的按钮选择照片，下载
6. 适配现在主流手机，苹果
7. 不需要电脑版
8. 你知不知道什么交面向用户，你现在的选择，下载按钮也太小了（附手机截图）
9. 而且也不美观
10. 找开源的设计模仿
11. ok，开源；加上ai提示词

## 复现建议 / Tips for reproducing

- 先让 AI 只做静态分析（只读转储文件），把结论写成报告；再让另一个 AI 会话核对报告里的地址和结论。
- 每次上相机前，先在电脑上跑同一份代码（本仓库 `wifi/` 里的电脑版测试、`tools/test_filter.py` 的 ARM 模拟器测试）。
- 手机界面让 AI 用无头浏览器按手机尺寸截图检查（`wifi/phone_test.py`），再到真手机上看。
