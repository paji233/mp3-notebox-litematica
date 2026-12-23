# MP3 NoteBox Litematica Generator（MP3 自动转音符盒 Litematica 投影）

一个可在本地离线运行的 Windows 小工具：把 MP3 放进去，自动生成可用 Litematica 粘贴演奏的 Minecraft 音符盒音乐机投影（`.litematic`），不需要安装 Minecraft 或 Java 服务端。

## 功能特性
- **离线神经网络扒谱**：内置 Spotify 开源 Basic Pitch（ONNX 模型）+ `onnxruntime` CPU 推理，自动提取旋律与低音伴奏。
- **三音色自动配器**：按音高映射到音符盒钢琴（`harp` / 泥土垫块）、贝斯（`bass` / 橡木木板垫块）与笛子（`flute` / 黏土垫块），保留原调音高，支持最多 4 音和弦。
- **多层蛇形红石电路**：按曲目跨度自动分层、蛇形排布，用中继器延迟链还原节拍；内置脉冲限幅启动器（无观察者，粘贴后零自启，播完自动归零）。
- **纯离线生成 `.litematic`**：直接写入正确的 `note_block` 乐器/音高、红石粉连接与中继器状态（Litematica 格式 6.1，DataVersion 4189 / MC 1.21.4）。

## 快速开始
环境要求：Windows + Python 3.10+（安装时勾选 `Add python.exe to PATH`）+ 装有 Litematica 的 Minecraft（建议 1.21.x）。

1. 克隆本仓库。
2. 把 `.mp3` 复制到 `放入MP3/` 文件夹（或直接把 MP3 拖到 `一键生成投影.bat` 图标上）。
3. 双击 `一键生成投影.bat`。首次运行若缺依赖会自动通过 pip 安装。
4. 生成结果位于 `生成结果/`：
   - `xxx_音符盒.litematic`：放入 `.minecraft/schematics/` 用 Litematica 加载。
   - `xxx_扒谱预览.mid`：参考 MIDI，可先试听确认扒谱效果。
   - `xxx_使用说明.txt`：该投影的尺寸、拉杆相对坐标与播放说明。

## 游戏内操作
1. 加载并粘贴投影（确保整个结构区块保持加载，可站在附近或用 `/forceload`）。
2. 拉杆在结构最底层上方 1 格的最边缘一排（下方有白色混凝土底座），精确偏移见对应的 `xxx_使用说明.txt`。
3. 右键拉杆打开 (ON) 开始播放；播完电路自动归零。
4. 重播：等本首播完后，先关 (OFF) 再开 (ON)。
5. 不要右键电路中的音符盒（会改音高），不要挖掉音符盒下方的乐器垫块。

## 命令行参数（可选）
```bash
python mp3_to_litematic.py song.mp3 --bpm 75 --start 30 --duration 60 --polyphony 4
```
- `--bpm`：目标速度（默认 75 BPM，自动对齐整数红石刻网格）。
- `--start` / `--duration`：截取片段（秒），默认整首。
- `--polyphony`：同一时刻最大发声音符数 1~4（默认 4）。
- `--onset-threshold` / `--frame-threshold`：扒谱阈值，漏音偏多可适当调低。

## 验证情况
电路已在 Minecraft Java 1.21.4 原版服务端自动化实测：纯离线生成（不经服务端修正方块状态）的 `.litematic` 粘贴后静置零自启，完整播放测试 0 漏音、0 多音、0 音色错误且所有音符节拍偏移严格一致，多轮重播一致。

## 许可与致谢
- 本工具自写的电路生成与封装代码采用 MIT 协议（见 `LICENSE`）。
- 自动扒谱使用 Spotify 的 [Basic Pitch](https://github.com/spotify/basic-pitch)（Apache License 2.0），相关源码与 `nmp.onnx` 模型位于 `basic_pitch/` 目录，原始许可与版权归 Spotify AB 所有（见 `basic_pitch/LICENSE`）。
