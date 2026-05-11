#!/usr/bin/env python3
"""
通用 auto-pick highlight 生成器:
  1. 自动按时长启发式选段 (短的全用, 长的取中段)
  2. 控制总时长 (按clip数自适应)
  3. 渲染视频段 (4K 横屏 + 模糊填充竖屏)
  4. 追加照片 slideshow (如果有照片)
  5. 加 BGM (随机选 4 首之一, 30% BGM + 40% 原声)

用法: highlight_auto.py <trip 文件夹>
"""
import sys, shutil, subprocess, json, re, random
from pathlib import Path
sys.path.insert(0, 'SCRIPTS_DIR')
from render_seg import render_segment, concat_segments, add_bgm
from slideshow import make_slideshow, append_to_highlights

BGM_DIR = Path("BGM_DIR")
BGM_TRACKS = sorted(BGM_DIR.glob("*.mp3")) if BGM_DIR.exists() else []


def pick_clips(video_dir: Path, target_total_sec: int = None):
    """启发式选段：每段决定起点+时长"""
    videos = sorted([f for f in video_dir.iterdir() if f.is_file()
                     and f.suffix.lower() in {'.mp4','.mov'} and not f.name.startswith('.')])
    plans = []
    for v in videos:
        try:
            d = float(subprocess.check_output(
                ['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0', str(v)],
                text=True, stderr=subprocess.DEVNULL, timeout=5).strip())
        except Exception:
            continue
        if d < 2: continue  # 太短废片
        # 决定切点
        if d <= 5:    ss, dur = 0.2, d - 0.4  # 几乎全用
        elif d <= 12: ss, dur = max(0.5, (d-5)/2), 5
        elif d <= 30: ss, dur = d * 0.25, 6
        elif d <= 60: ss, dur = d * 0.25, 7
        else:         ss, dur = d * 0.30, 8
        plans.append((v.name, ss, dur, ''))

    n = len(plans)
    if n == 0: return [], 0

    # 目标总时长
    if target_total_sec is None:
        if n <= 15:    target_total_sec = max(30, sum(p[2] for p in plans))
        elif n <= 30:  target_total_sec = 75
        elif n <= 60:  target_total_sec = 100
        elif n <= 100: target_total_sec = 150
        else:          target_total_sec = 240

    total_now = sum(p[2] for p in plans)
    # 如果总长太长, 按时间均匀抽样
    if total_now > target_total_sec * 1.2:
        keep_ratio = target_total_sec / total_now
        keep_n = max(8, int(n * keep_ratio))
        step = n / keep_n
        plans = [plans[int(i * step)] for i in range(keep_n)]

    return plans, sum(p[2] for p in plans)


def find_video_dir(trip: Path):
    """找视频目录: trip/视频/ 或 trip/ 直接放视频"""
    sub = trip / "视频"
    if sub.exists(): return sub
    # 直接在 trip 根
    has_v = any(f.suffix.lower() in {'.mp4','.mov'} for f in trip.iterdir() if f.is_file())
    return trip if has_v else None


def find_photo_dir(trip: Path):
    sub = trip / "照片"
    if sub.exists(): return sub
    return None


def process(trip: Path):
    print(f"\n{'='*60}\n📁 {trip.name}\n{'='*60}")

    video_dir = find_video_dir(trip)
    if not video_dir:
        print("  ⚠ 无视频")
        return False

    plans, total = pick_clips(video_dir)
    if not plans:
        print("  ⚠ 无可用段")
        return False
    print(f"  视频段: {len(plans)} 段, ~{total:.0f}s")

    tmp = Path(f"/tmp/auto_{trip.name}_segs")
    if tmp.exists(): shutil.rmtree(tmp)
    tmp.mkdir(parents=True)

    # 渲染段
    seg_paths = []
    for i, (name, ss, dur, _) in enumerate(plans, 1):
        out = tmp / f"seg_{i:03d}.mp4"
        ok, info = render_segment(video_dir / name, ss, dur, out)
        if ok:
            seg_paths.append(out)
        if i % 10 == 0 or i == len(plans):
            print(f"    渲染 {i}/{len(plans)}", flush=True)

    if not seg_paths:
        print("  ✗ 全部段渲染失败"); return False

    # 拼接视频段
    video_only = trip / "_video_only.mp4"
    ok, info = concat_segments(seg_paths, video_only)
    if not ok:
        print(f"  ✗ 视频段拼接失败: {info}"); return False
    d_v = float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0', str(video_only)], text=True).strip())
    print(f"  ✓ 视频段: {d_v:.0f}s")

    # 加 slideshow (如果有照片)
    photo_dir = find_photo_dir(trip)
    if photo_dir:
        # 按 trip 大小决定照片数
        photo_count = sum(1 for f in photo_dir.iterdir() if f.is_file() and not f.name.startswith('.'))
        if photo_count >= 20: target_n = 25
        elif photo_count >= 5: target_n = min(photo_count, 15)
        else: target_n = photo_count

        if target_n > 0:
            slide = trip / "_slideshow.mp4"
            slide_tmp = Path(f"/tmp/auto_{trip.name}_slide")
            if make_slideshow(photo_dir, target_n, slide, slide_tmp):
                with_photos = trip / "_with_photos.mp4"
                if append_to_highlights(video_only, slide, with_photos):
                    base = with_photos
                    slide.unlink(missing_ok=True)
                    print(f"  ✓ 加上 {target_n} 张照片 slideshow")
                else:
                    base = video_only
            else:
                base = video_only
        else:
            base = video_only
    else:
        base = video_only

    # 加 BGM (按 trip 名字 hash 选一首, 同 trip 始终同一首)
    if BGM_TRACKS:
        bgm = BGM_TRACKS[hash(trip.name) % len(BGM_TRACKS)]
        final = trip / "highlights_final.mp4"
        ok, info = add_bgm(base, bgm, final, bgm_vol=0.3, orig_vol=0.4)
        if ok:
            sz = final.stat().st_size / (1<<20)
            d = float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0', str(final)], text=True).strip())
            print(f"  ✓ {final.name}  {sz:.0f}MB · {d:.0f}s · BGM={bgm.stem}")
            # 清理中间产物
            video_only.unlink(missing_ok=True)
            (trip / "_with_photos.mp4").unlink(missing_ok=True)
            return True
        else:
            print(f"  ✗ BGM 失败: {info}")

    return False


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print("用法: highlight_auto.py <trip 文件夹>")
        sys.exit(1)
    trip = Path(sys.argv[1])
    if not trip.is_dir():
        print(f"❌ 不存在: {trip}"); sys.exit(1)
    process(trip)
