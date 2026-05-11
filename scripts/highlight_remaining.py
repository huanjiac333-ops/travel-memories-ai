#!/usr/bin/env python3
"""批量补齐剩余 trip"""
import os
import sys, shutil, subprocess
from pathlib import Path
sys.path.insert(0, 'SCRIPTS_DIR')
from render_seg import render_segment, concat_segments, add_bgm
from slideshow import make_slideshow, append_to_highlights

BGM_DIR = Path(os.environ.get("BGM_DIR", str(Path.home() / "Desktop/bgm")))
BGM_TRACKS = sorted(BGM_DIR.glob("*.mp3"))


def auto_pick(video_dir: Path, target_total: int = None):
    """启发式选段"""
    videos = sorted([f for f in video_dir.iterdir() if f.is_file()
                     and f.suffix.lower() in {'.mp4','.mov'} and not f.name.startswith('.')])
    plans = []
    for v in videos:
        try:
            d = float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0', str(v)], text=True, stderr=subprocess.DEVNULL, timeout=5).strip())
        except: continue
        if d < 2: continue
        if d <= 5: ss, dur = 0.2, d - 0.4
        elif d <= 12: ss, dur = max(0.5, (d-5)/2), 5
        elif d <= 30: ss, dur = d * 0.25, 6
        elif d <= 60: ss, dur = d * 0.25, 7
        else: ss, dur = d * 0.30, 8
        plans.append((v.name, ss, dur))

    n = len(plans)
    if n == 0: return []
    if target_total is None:
        if n <= 15: target_total = max(30, sum(p[2] for p in plans))
        elif n <= 30: target_total = 75
        elif n <= 60: target_total = 100
        elif n <= 100: target_total = 150
        else: target_total = 240

    total_now = sum(p[2] for p in plans)
    if total_now > target_total * 1.2:
        keep_n = max(8, int(n * target_total / total_now))
        step = n / keep_n
        plans = [plans[int(i * step)] for i in range(keep_n)]
    return plans


def process(trip_path: str):
    trip = Path(trip_path)
    print(f"\n{'='*50}\n📁 {trip.name}\n{'='*50}")

    video_dir = trip / "视频"
    photo_dir = trip / "照片"
    has_videos = video_dir.exists() and any(f.is_file() and f.suffix.lower() in {'.mp4','.mov'} and not f.name.startswith('.') for f in video_dir.iterdir())
    has_photos = photo_dir.exists() and any(f.is_file() and not f.name.startswith('.') for f in photo_dir.iterdir())

    base = None
    tmp = Path(f"/tmp/rem_{trip.name}_segs")
    if tmp.exists(): shutil.rmtree(tmp)
    tmp.mkdir(parents=True)

    # 视频段
    if has_videos:
        plans = auto_pick(video_dir)
        print(f"  视频: {len(plans)} 段")
        seg_paths = []
        for i, (name, ss, dur) in enumerate(plans, 1):
            out = tmp / f"seg_{i:03d}.mp4"
            ok, info = render_segment(video_dir / name, ss, dur, out)
            if ok: seg_paths.append(out)
            if i % 20 == 0 or i == len(plans):
                print(f"    渲染 {i}/{len(plans)}", flush=True)
        video_only = trip / "_video_only.mp4"
        if seg_paths and concat_segments(seg_paths, video_only)[0]:
            base = video_only

    # 加 slideshow
    if has_photos:
        n_p = sum(1 for f in photo_dir.iterdir() if f.is_file() and not f.name.startswith('.'))
        target = 30 if n_p > 100 else (20 if n_p > 30 else min(n_p, 15))
        slide = trip / "_slideshow.mp4"
        slide_tmp = Path(f"/tmp/rem_{trip.name}_slide")
        if make_slideshow(photo_dir, target, slide, slide_tmp):
            if base:
                with_photos = trip / "_with_photos.mp4"
                if append_to_highlights(base, slide, with_photos):
                    base = with_photos
                    slide.unlink(missing_ok=True)
            else:
                base = slide

    if not base: print("  ✗ 无可用内容"); return

    # 加 BGM
    out = trip / "highlights_final.mp4"
    bgm = BGM_TRACKS[hash(trip.name) % len(BGM_TRACKS)]
    ok, info = add_bgm(base, bgm, out, bgm_vol=0.3, orig_vol=0.4)
    if ok:
        sz = out.stat().st_size / (1<<20)
        d = float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0', str(out)], text=True).strip())
        print(f"  ✓ {out.name} {sz:.0f}MB · {d:.0f}s")
    # 清理
    for f in ['_video_only.mp4', '_with_photos.mp4', '_slideshow.mp4']:
        (trip / f).unlink(missing_ok=True)


# 待处理: 编辑下面的 TARGETS 列表，填你想批量处理的 trip 文件夹名
ROOT = Path(os.environ.get("TRIPS_ROOT", str(Path.home() / "Desktop/trips")))
TARGETS = [
    # 例:
    # "202405-Hawaii",
    # "202410-Iceland",
    # "Family-Photos",
]
for n in TARGETS:
    p = ROOT / n
    if p.exists(): process(str(p))
