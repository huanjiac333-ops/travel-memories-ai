#!/usr/bin/env python3
"""
Trip 内规范化:
  - 把 trip 下所有视频/照片 (含嵌套子文件夹) 收集起来
  - 按 EXIF/ffprobe/文件名 取日期
  - 按时间排序后, 移到 <trip>/视频/MM-DD-NNN.ext 和 <trip>/照片/MM-DD-NNN.ext
  - 跨年 trip 用 YYYY-MM-DD-NNN
  - 删除空旧子文件夹

用法: normalize_trip.py <trip 文件夹>
     normalize_trip.py --all   # 跑所有未规范化的
"""
import os
import sys
import re
import json
import shutil
import subprocess
from pathlib import Path
from datetime import date, datetime, timezone
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

TRIPS_ROOT = Path(os.environ.get("TRIPS_ROOT", str(Path.home() / "Desktop/trips")))
SKIP_TRIPS = {'__重复__', '99-未知-待归类'}
VIDEO_EXTS = {'.mp4', '.mov'}
PHOTO_EXTS = {'.jpg','.jpeg','.png','.heic','.heif','.dng','.nef','.livp','.bmp','.tif','.tiff'}


def date_from_name(name: str):
    pats = [
        r'^DJI_(\d{4})(\d{2})(\d{2})\d{6}',
        r'^dji_(?:fly|mimo|export)_(\d{4})(\d{2})(\d{2})_\d{6}',
        r'^dji_export_photo_(\d{4})(\d{2})(\d{2})\d+',
        r'^IMG_(\d{4})(\d{2})(\d{2})_?\d+',
        r'^IMG_(\d{4})(\d{2})(\d{2})\d+',
        r'^VID(\d{4})(\d{2})(\d{2})\d{6}',
        r'^VIDEO_(\d{4})(\d{2})(\d{2})_\d+',
        r'^PXL_(\d{4})(\d{2})(\d{2})_\d+',
        r'^Record_(\d{4})-(\d{2})-(\d{2})',
        r'^Screenshot_(\d{4})-(\d{2})-(\d{2})',
        r'^lv_\d+_(\d{4})(\d{2})(\d{2})\d{6}',
        r'^(\d{4})-(\d{2})-(\d{2})[\s_]\d+',
        r'^(\d{4})(\d{2})(\d{2})_\d+',
    ]
    for p in pats:
        m = re.match(p, name)
        if m:
            try: return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError: continue
    m = re.match(r'^(?:compose_video|mmexport)(\d{13})', name)
    if m:
        try: return datetime.fromtimestamp(int(m.group(1))/1000, tz=timezone.utc).date()
        except (ValueError, OSError): pass
    return None


def date_from_ffprobe(p: Path):
    try:
        out = subprocess.check_output(['ffprobe','-v','error','-show_format','-of','json', str(p)],
            text=True, stderr=subprocess.DEVNULL, timeout=8)
        tags = json.loads(out).get('format', {}).get('tags', {}) or {}
        ad = tags.get('com.apple.quicktime.creationdate')
        if ad:
            for fmt in ('%Y-%m-%dT%H:%M:%S%z','%Y-%m-%dT%H:%M:%S.%f%z'):
                try: return datetime.strptime(ad, fmt).date()
                except ValueError: pass
        ct = tags.get('creation_time')
        if ct:
            try: return datetime.strptime(ct[:19], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc).date()
            except ValueError: pass
    except Exception: pass
    return None


def date_from_sips(p: Path):
    try:
        out = subprocess.check_output(['sips','-g','creation',str(p)], stderr=subprocess.DEVNULL, text=True, timeout=8)
        m = re.search(r'creation:\s*(\d{4}):(\d{2}):(\d{2})', out)
        if m: return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except: pass
    return None


def get_date(p: Path, kind: str):
    d = date_from_name(p.name)
    if d: return d
    if kind == 'video':
        d = date_from_ffprobe(p)
    else:
        d = date_from_sips(p)
    if d: return d
    # mtime fallback
    try: return datetime.fromtimestamp(p.stat().st_mtime).date()
    except: return None


def normalize_trip(trip: Path, multi_year: bool = False):
    """规范化一个 trip 内所有文件"""
    if not trip.is_dir(): return False, "不存在"
    if trip.name in SKIP_TRIPS: return False, "skip"

    # 收集所有媒体文件 (递归, 跳过 highlights* 和已经在 视频/照片/ 下的)
    files = []
    for f in trip.rglob('*'):
        if not f.is_file() or f.name.startswith('.'): continue
        if f.name.startswith('highlights'): continue
        if f.name.startswith('_'): continue
        ext = f.suffix.lower()
        if ext in VIDEO_EXTS:
            files.append((f, 'video'))
        elif ext in PHOTO_EXTS:
            files.append((f, 'photo'))

    if not files: return False, "无媒体文件"

    print(f"  📁 {trip.name}: {len(files)} 个文件待规范化", flush=True)

    # 并行取日期
    def probe(item):
        f, kind = item
        return f, kind, get_date(f, kind)

    print(f"     并行取日期...", flush=True)
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(probe, files))

    # 按 (kind, date) 分组排序+编号
    by_kind_date = defaultdict(list)
    no_date = []
    for f, kind, d in results:
        if d:
            by_kind_date[(kind, d)].append(f)
        else:
            no_date.append((f, kind))

    # 生成 plan: src → dst
    plan = []
    for (kind, d), fs in by_kind_date.items():
        fs.sort(key=lambda x: x.name)
        for i, src in enumerate(fs, 1):
            sub = "视频" if kind == "video" else "照片"
            if multi_year:
                new_name = f"{d.year:04d}-{d.month:02d}-{d.day:02d}-{i:03d}{src.suffix.lower()}"
            else:
                new_name = f"{d.month:02d}-{d.day:02d}-{i:03d}{src.suffix.lower()}"
            dst = trip / sub / new_name
            plan.append((src, dst))

    # 无日期的: 进 99 不在这里处理, 仅就地
    for f, kind in no_date:
        sub = "视频" if kind == "video" else "照片"
        dst = trip / sub / "_无日期" / f.name
        plan.append((f, dst))

    # 唯一性
    target_set = set()
    new_plan = []
    for src, dst in plan:
        actual = dst
        i = 1
        while str(actual) in target_set or actual.exists() and actual != src:
            actual = dst.parent / f"{dst.stem}_{i}{dst.suffix}"
            i += 1
        target_set.add(str(actual))
        new_plan.append((src, actual))
    plan = new_plan

    # 两阶段移动
    print(f"     Phase 1: 临时名...", flush=True)
    temp_pairs = []
    for i, (src, dst) in enumerate(plan, 1):
        if src == dst: continue  # 已经对了
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.parent / f"__tmp_{i:05d}__{src.name}"
        try:
            shutil.move(str(src), str(tmp))
            temp_pairs.append((tmp, dst))
        except Exception as e:
            print(f"     ✗ phase1: {src.name}: {e}")

    print(f"     Phase 2: 终名...", flush=True)
    moved = 0
    for tmp, dst in temp_pairs:
        try:
            shutil.move(str(tmp), str(dst))
            moved += 1
        except Exception as e:
            print(f"     ✗ phase2: {tmp.name}: {e}")

    # 清理空文件夹 (除 视频/照片 主目录)
    for sub in sorted(trip.rglob('*'), reverse=True):
        if sub.is_dir() and sub != trip and sub.name not in ('视频', '照片'):
            try:
                non_hidden = [c for c in sub.iterdir() if not c.name.startswith('.')]
                if not non_hidden:
                    shutil.rmtree(sub)
            except: pass

    print(f"     ✓ 移动 {moved} 个", flush=True)
    return True, f"{moved}/{len(plan)}"


def main():
    if len(sys.argv) < 2:
        print(__doc__); sys.exit(1)

    if sys.argv[1] == '--all':
        # 跑所有 (跳过已经标准化的)
        trips = []
        for p in sorted(TRIPS_ROOT.iterdir()):
            if not p.is_dir() or p.name in SKIP_TRIPS: continue
            has_v = (p / "视频").exists()
            has_p = (p / "照片").exists()
            # 如果根目录直接有视频/照片, 或子文件夹有, 都需要规范化
            root_has_media = any(f.is_file() and f.suffix.lower() in VIDEO_EXTS|PHOTO_EXTS
                                 and not f.name.startswith('.') and not f.name.startswith('highlights')
                                 for f in p.iterdir())
            if has_v and has_p and not root_has_media: continue  # 已规范
            trips.append(p)
        print(f"=== 待规范化 {len(trips)} 个 trip ===\n")

        # 跨年文件夹判断 (名字不带 YYYYMM 前缀的算多年)
        for t in trips:
            multi_year = not re.match(r'^\d{6}-', t.name)
            normalize_trip(t, multi_year=multi_year)
    else:
        trip = Path(sys.argv[1])
        multi_year = not re.match(r'^\d{6}-', trip.name)
        normalize_trip(trip, multi_year=multi_year)


if __name__ == '__main__':
    main()
