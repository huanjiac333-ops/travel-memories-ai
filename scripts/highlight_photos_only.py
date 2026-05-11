#!/usr/bin/env python3
"""纯照片 trip 批量做 slideshow + BGM 成 highlights_final.mp4"""
import os
import sys, shutil, subprocess
from pathlib import Path
sys.path.insert(0, 'SCRIPTS_DIR')
from slideshow import make_slideshow
from render_seg import add_bgm

# 4 首 BGM 轮换
BGM_DIR = Path(os.environ.get("BGM_DIR", str(Path.home() / "Desktop/bgm")))
BGM_TRACKS = sorted(BGM_DIR.glob("*.mp3"))


def process(trip: Path):
    photo_dir = trip / "照片"
    if not photo_dir.exists(): return False
    photos = [f for f in photo_dir.iterdir() if f.is_file() and not f.name.startswith('.')]
    n = len(photos)
    if n < 1: return False

    # 选片数: 越多 trip 选越多, 上限 30
    if n <= 5: target = n
    elif n <= 30: target = min(n, 15)
    elif n <= 100: target = 20
    elif n <= 300: target = 25
    else: target = 30

    print(f"\n📁 {trip.name} ({n} 照片 → 选 {target})")
    slide = trip / "_slideshow.mp4"
    tmp = Path(f"/tmp/po_{trip.name}_slide")
    if not make_slideshow(photo_dir, target, slide, tmp): return False

    # 加 BGM
    out = trip / "highlights_final.mp4"
    bgm = BGM_TRACKS[hash(trip.name) % len(BGM_TRACKS)]
    ok, info = add_bgm(slide, bgm, out, bgm_vol=0.3, orig_vol=0.4)
    if ok:
        sz = out.stat().st_size / (1<<20)
        d = float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0', str(out)], text=True).strip())
        print(f"  ✓ {out.name} {sz:.0f}MB · {d:.0f}s · BGM={bgm.stem}")
    slide.unlink(missing_ok=True)
    return ok


# 待处理: 编辑下面 TARGETS 列表，填你想批量处理的纯照片 trip 文件夹名
TARGETS = [
    # 例:
    # "202405-Hawaii-photos",
    # "Family-Photos",
]
ROOT = Path(os.environ.get("TRIPS_ROOT", str(Path.home() / "Desktop/trips")))
for n in TARGETS:
    p = ROOT / n
    if p.exists():
        process(p)
