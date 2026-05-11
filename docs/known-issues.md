# 真实踩过的坑

## ffmpeg 音画不同步

**症状**：剪辑完播放发现声音比画面早/晚几十毫秒。

**根因**：
```bash
ffmpeg -ss 10 -i input.mp4 -t 5 ...   # ❌ 快但可能不同步
```

`-ss` 放在 `-i` 之前是"输入级 seek"（fast seek），ffmpeg 跳到最近关键帧，但音频解码起点可能跟视频不一致。

**修复**：
```bash
ffmpeg -i input.mp4 -ss 10 -t 5 ...   # ✓ 慢一点但同步精确
```

`-ss` 放 `-i` 之后是"输出级 seek"（accurate seek），强制完整解码后再切，音画同步保证。代价是速度慢一些。

---

## 拼接后段视频没声音

**症状**：5 段视频拼接，前 2 段有声音，第 3 段开始静音直到结尾。

**根因**：第 3 段源文件**根本没有音频流**（某些拍摄模式不录音、屏幕录制等）。当用 `ffmpeg -c copy` concat 时，第一个无音轨段之后**整个音频时间线被打断**。

**修复**：渲染每段时强制统一音频规格，无音轨则生成静音 AAC：
```bash
# 检查是否有音轨
ffprobe ... | grep "codec_type=audio"

# 没音轨则补静音
ffmpeg -i input.mp4 -ss 10 -t 5 \
       -f lavfi -t 5 -i 'anullsrc=r=48000:cl=stereo' \
       -map 0:v -map 1:a \
       -c:v libx264 -c:a aac \
       output.mp4
```

---

## HEVC 4K 60fps 播放器卡死

**症状**：用 `hevc_videotoolbox` 编码出 4K HEVC 文件，QuickTime/Apple TV 播到一半就卡。

**根因**：HEVC 4K 60fps 解码负载高，老一些的播放器解不了。

**修复**：换 `libx264` (H.264)。文件大 2-3 倍但兼容性强很多。

```bash
# 改这里
-c:v hevc_videotoolbox -q:v 50  # 卡
-c:v libx264 -preset medium -crf 18  # 流畅
```

---

## 旋转元数据 90 vs -90 拼接错向

**症状**：竖屏视频拼接，结果某些段播放时倒过来或侧躺。

**根因**：手机/相机的"竖屏"实际是横屏 sensor + rotation 元数据。rotation=90 和 rotation=-90 都显示成竖屏，但旋转方向不同。`ffmpeg -c copy` concat 会继承第一段的 rotation tag → 后续 rotation 不同的段方向错。

**修复**：
- 严格无损：只用同 rotation 的段（损失部分素材）
- 视觉无损：用 filter chain 重编码统一旋转：
  ```bash
  ffmpeg -i input.mp4 -vf "scale=...,format=yuv420p" \
         -c:v libx264 ...
  # ffmpeg 会自动应用 rotation 元数据，输出帧已经是正方向
  ```

---

## sips 不能读 SD 卡 EXIF

**症状**：在 SD 卡（`/Volumes/...`）上跑 `sips -g creation file.mp4`，返回空。

**根因**：macOS Spotlight 默认不索引外置盘，`sips` 依赖 Spotlight 元数据。

**修复**：用 `ffprobe` 替代（直接读文件，不依赖系统索引）：
```python
# 跨盘通用
out = subprocess.check_output(
    ['ffprobe','-v','error','-show_format','-of','json', file],
    text=True)
tags = json.loads(out)['format'].get('tags', {})
date = tags.get('com.apple.quicktime.creationdate') or tags.get('creation_time')
```

---

## DJI Pocket 3 无 GPS

**症状**：想根据 GPS 自动归类地点，发现 DJI 视频元数据里没 GPS 字段。

**根因**：Pocket 3 没 GPS 芯片。**只有连接 DJI Mimo App 拍摄时**才能记 GPS，且写在单独的 .SRT 字幕文件里。

**解决**：
- 接受现实：用文件名时间戳代替地点判断
- iPhone 视频有 GPS（`com.apple.quicktime.location.ISO6709`）
- 用 OpenStreetMap Nominatim 反向地理编码（免费无 key）

---

## DJI Mimo 处理过的视频元数据日期被改写

**症状**：明明是 5 月拍的视频，元数据 `creation_time` 显示 6 月。

**根因**：DJI Mimo App 给视频加滤镜/glamour 效果时，会把"处理时间"写成新的 creation_time。原始拍摄时间只在文件名里（`dji_mimo_YYYYMMDD_HHMMSS_*_video_glamour.mp4`）。

**修复**：优先解析文件名时间戳，元数据当 fallback：
```python
# DJI mimo: dji_mimo_20250502_004322_*
m = re.match(r'^dji_mimo_(\d{4})(\d{2})(\d{2})_\d{6}', filename)
if m:
    real_date = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
```

---

## ffmpeg 切片起点超过视频时长导致 0 字节输出

**症状**：要切某段视频的 3-8s，结果输出文件 0 字节。

**根因**：源视频实际只有 2.5s，但 `-ss 3` 越界。ffmpeg 不报错，输出空文件。

**修复**：先 ffprobe 拿真实时长，自动夹取：
```python
actual_dur = get_duration(src)
if ss + dur > actual_dur - 0.1:
    ss = max(0, actual_dur - dur - 0.1)
    dur = min(dur, actual_dur - ss - 0.05)
```

---

## 中文 Trip 文件夹名同月份排序乱

**症状**：trips/ 下 `YYYY-MM_xxx` 风格命名，同月份多个 trip 时按 Unicode 排，跟时间无关。

**根因**：中文按 Unicode 码点排，跟拼音/时间无关。

**修复**：在文件夹名里加日期前缀：
```
YYYYMM-DD-地点A
YYYYMM-DD-地点B
```

或更简洁：`YYYYMM-地点`（同月份的内部混乱可接受）。
