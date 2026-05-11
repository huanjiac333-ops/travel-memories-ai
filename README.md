# Travel Memories AI

> 让 Claude Code（或任何多模态 AI agent）帮你整理 N 年的旅行素材，自动剪出每次旅行的高光成片 + 照片轮播 + 背景音乐。

## 这是什么

一套 Python + ffmpeg 脚本流水线，配合 [Claude Code](https://claude.ai/code) 的多模态视觉能力，把散落多年的旅行照片视频做完整的归档：

- **归类**：按 EXIF 拍摄日期自动聚类成"行程"
- **去重**：MD5 + 感知哈希 (pHash)，剔除重复
- **规范化**：统一命名 `MM-DD-NNN.mp4` / `照片`、`视频` 子文件夹
- **AI 选段**：把视频缩略图拼成 contact sheet，让 Claude Code "看图选高光段"
- **剪辑**：ffmpeg 视觉无损 H.264 CRF 18，竖屏自动加模糊背景填充
- **照片轮播**：pHash 去重精选 + Ken Burns 推镜效果
- **BGM 混音**：30% 背景音乐 + 40% 原声，自动循环匹配视频长度
- **安全保障**：两阶段原子移动，不丢任何文件

## 工作流程

```
原始素材文件夹 (N GB 的照片视频)
        ↓
   [scan + normalize]      规范化命名 + 视频/照片分子文件夹
        ↓
   [regroup by date]       按 EXIF 日期聚类成行程
        ↓
   [dedupe MD5]            去除字节级完全重复
        ↓
   [Claude Code 看图]      AI 视觉选段：建 contact sheet → 让 AI 设计剪辑方案
        ↓
   [ffmpeg render]         4K H.264 视觉无损输出，竖屏加模糊填充
        ↓
   [slideshow + BGM]       照片轮播 + 背景音乐
        ↓
   highlights_final.mp4    每个行程一个成片
```

## 实际效果

作者用这套工具整理了**多年混乱的旅行素材**：
- 数十个 trip 文件夹自动归类
- 重复文件检测节省数十 GB
- 每个 trip 自动生成 1-5 分钟的高光成片
- 总成片时长合计数十分钟

## 快速开始

### 前置依赖

- macOS（Linux 需要把 `sips` 替换成 `exiftool`；Windows 需更多适配）
- Python 3.9+
- [ffmpeg](https://ffmpeg.org/) (`brew install ffmpeg`)
- [Claude Code](https://claude.ai/code)（用于视觉选段；用别的多模态 agent 如 Cursor 也行）

### 1. 整理素材

```bash
# 规范化某个 trip 文件夹（按 EXIF 时间命名 + 视频/照片 分子目录）
python3 scripts/normalize_trip.py /path/to/trip/folder
```

### 2. 去重

```bash
# 扫描重复（只读）
python3 scripts/dedupe_trips.py /path/to/trips/root
# 移到 __重复__/（可逆）
python3 scripts/dedupe_trips.py /path/to/trips/root --move
```

### 3. 让 Claude Code 设计剪辑方案

打开 Claude Code，告诉它：

```
帮我对 /path/to/trip 做高光剪辑：
1. 抽每个视频的缩略图，做成 contact sheet
2. 你看图后挑 20-30 段精华
3. 用我提供的 render_seg.py + slideshow.py 渲染
```

它会自动调用 ffmpeg、读图、设计剪辑、输出 `highlights_final.mp4`。

详细 prompt 模板见 [docs/prompt-examples.md](docs/prompt-examples.md)。

### 4. 完全 auto pick（不用 AI 视觉，启发式快速跑）

```bash
python3 scripts/highlight_auto.py /path/to/trip
```

## 核心方法论

详见 [docs/methodology.md](docs/methodology.md)：
- 选段三层判断（淘汰、截取、节奏）
- 自适应总时长公式
- 横竖混合素材的 4 种解法

## 踩过的坑

详见 [docs/known-issues.md](docs/known-issues.md)：
- ffmpeg `-ss` 在 `-i` 前后的音画同步差异
- 没音轨段拼接导致后续静音
- HEVC 4K 60fps 在浏览器/QuickTime 卡顿
- rotation=90 vs -90 元数据导致拼接错向
- DJI Mimo 处理过的视频元数据日期被改写
- ...等 8 个真实坑+解法

## 项目结构

```
travel-memories-ai/
├── scripts/
│   ├── scan_trips.py            扫视频建日期缓存
│   ├── scan_photos.py           扫照片建日期缓存
│   ├── normalize_trip.py        规范化命名+目录结构
│   ├── dedupe_trips.py          MD5 去重
│   ├── regroup_v3.py            按日期归类到行程（含示例 TRIPS_DEF 模板）
│   ├── render_seg.py            视频段渲染（核心工具）
│   ├── slideshow.py             照片轮播 Ken Burns
│   ├── highlight_auto.py        启发式自动选段
│   ├── highlight_photos_only.py 纯照片 trip 批处理
│   ├── highlight_remaining.py   混合 trip 批处理
│   └── verify_copy.py           MD5 校验工具
└── docs/
    ├── methodology.md           剪辑方法论
    ├── known-issues.md          真实踩坑+解法
    └── prompt-examples.md       Claude Code prompt 模板
```

## 配置

脚本里大部分路径需要按你自己的素材位置调整。建议把 `/path/to/trips/root` 替换成你实际的目录（如 `~/Desktop/trips`）。

## License

MIT — 随便拿去改/用/商用。

## 致谢

- 背景音乐：[Kevin MacLeod / Incompetech](https://incompetech.com/)（CC BY 3.0），下载到 `~/Desktop/bgm/`
- 这套工具的诞生过程：跟 Claude Code 协作了一整天，AI 帮看了几千张缩略图设计剪辑方案，纯人工根本做不到这个工作量
