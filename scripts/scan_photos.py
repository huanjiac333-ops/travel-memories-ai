#!/usr/bin/env python3
"""扫描 Pictures/ 下所有照片，按日期聚类，识别能匹配已有行程的 vs 需新建行程的。

并行 sips + 文件名解析 + 缓存到 .photo_meta_cache.json。
"""
import sys
import re
import json
import subprocess
from pathlib import Path
from datetime import date, datetime, timezone
from collections import defaultdict, Counter
from concurrent.futures import ThreadPoolExecutor

ROOT = Path("/Volumes/SANDISK ELE/Movies")
PICTURES = ROOT / "Pictures"
CACHE_PATH = ROOT / ".photo_meta_cache.json"
PHOTO_EXTS = {'.jpg', '.jpeg', '.png', '.heic', '.heif', '.dng', '.raw', '.cr2', '.nef', '.arw'}


def date_from_filename(name: str):
    patterns = [
        r'^dji_(?:fly|mimo|export)_(\d{4})(\d{2})(\d{2})_\d{6}',
        r'^DJI_(\d{4})(\d{2})(\d{2})\d{6}',
        r'^IMG_(\d{4})(\d{2})(\d{2})_\d+',           # IMG_20250510_204405
        r'^IMG_(\d{4})(\d{2})(\d{2})\d+',            # IMG_20250510204405
        r'^PXL_(\d{4})(\d{2})(\d{2})_\d+',           # Pixel
        r'^Screenshot_(\d{4})-(\d{2})-(\d{2})',
        r'^(\d{4})-(\d{2})-(\d{2})[\s_]',            # 2025-05-10_xxx
        r'^(\d{4})(\d{2})(\d{2})_\d+',
    ]
    for pat in patterns:
        m = re.match(pat, name)
        if m:
            try:
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                continue
    m = re.match(r'^mmexport(\d{13})', name)
    if m:
        try:
            return datetime.fromtimestamp(int(m.group(1)) / 1000, tz=timezone.utc).date()
        except (ValueError, OSError):
            pass
    return None


def date_from_sips(path: Path):
    try:
        out = subprocess.check_output(
            ['sips', '-g', 'creation', str(path)],
            stderr=subprocess.DEVNULL, text=True, timeout=15,
        )
        m = re.search(r'creation:\s*(\d{4}):(\d{2}):(\d{2})', out)
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except Exception:
        pass
    return None


def get_date(path: Path):
    d = date_from_filename(path.name)
    if d:
        return d.isoformat(), '文件名'
    d = date_from_sips(path)
    if d:
        return d.isoformat(), 'EXIF'
    return None, '无'


def collect():
    return [
        p for p in PICTURES.rglob('*')
        if p.is_file()
        and p.suffix.lower() in PHOTO_EXTS
        and not p.name.startswith('.')
    ]


def main():
    files = collect()
    print(f"扫描到 {len(files)} 张照片")

    cache = {}
    if CACHE_PATH.exists():
        try:
            cache = json.loads(CACHE_PATH.read_text())
        except Exception:
            pass
    print(f"缓存命中: {sum(1 for f in files if str(f) in cache)} / {len(files)}")

    todo = [f for f in files if str(f) not in cache]
    if todo:
        print(f"读 {len(todo)} 张新文件（并行 8 路）...")
        done = [0]

        def work(p):
            d, src = get_date(p)
            done[0] += 1
            if done[0] % 50 == 0 or done[0] == len(todo):
                print(f"  进度 {done[0]}/{len(todo)}", flush=True)
            return str(p), {'date': d, 'source': src}

        with ThreadPoolExecutor(max_workers=8) as ex:
            for path_str, info in ex.map(work, todo):
                cache[path_str] = info
        CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2))
        print(f"缓存已保存: {CACHE_PATH.name}")

    # 统计
    src_count = Counter()
    by_date = defaultdict(list)
    no_date = []
    for f in files:
        info = cache.get(str(f), {})
        src_count[info.get('source', '无')] += 1
        d = info.get('date')
        if d:
            by_date[d].append(f)
        else:
            no_date.append(f)

    print(f"\n日期来源: {dict(src_count)}")
    if no_date:
        print(f"⚠ 无日期的 {len(no_date)} 个")
        for f in no_date[:5]:
            print(f"   {f.name}")

    # 已有行程规则 - 编辑成你自己的 trips
    EXISTING_TRIPS = {
        # '202405-TripA': (date(2024, 5, 1), date(2024, 5, 5)),
        # '202410-TripB': (date(2024, 10, 1), date(2024, 10, 6)),
    }

    # 分配每个日期到行程或"未匹配"
    matched_dates = defaultdict(list)
    unmatched_dates = defaultdict(list)
    for d_str in sorted(by_date.keys()):
        d = date.fromisoformat(d_str)
        matched_to = None
        for label, (s, e) in EXISTING_TRIPS.items():
            if s <= d <= e:
                matched_to = label
                break
        if matched_to:
            matched_dates[matched_to].extend(by_date[d_str])
        else:
            unmatched_dates[d_str].extend(by_date[d_str])

    print("\n=== 能匹配已有行程的照片 ===")
    for label in sorted(matched_dates):
        files_in = matched_dates[label]
        size_mb = sum(f.stat().st_size for f in files_in) / (1 << 20)
        print(f"  {label}: {len(files_in)} 张, {size_mb:.0f}M")

    print("\n=== 不匹配已有行程的照片，按 14 天间隔聚类成新行程 ===")
    sorted_unmatched = sorted(unmatched_dates.keys())
    if not sorted_unmatched:
        print("  无")
        return
    clusters = []
    current = []
    for ds in sorted_unmatched:
        d = date.fromisoformat(ds)
        if not current:
            current.append(ds)
            continue
        last = date.fromisoformat(current[-1])
        if (d - last).days <= 14:
            current.append(ds)
        else:
            clusters.append(current)
            current = [ds]
    if current:
        clusters.append(current)

    print(f"\n共 {len(clusters)} 段新行程：\n")
    print(f"{'#':>3}  {'日期范围':<28}  {'天数':>4}  {'照片':>5}  {'大小':>8}")
    print('  '.join(['-'*3, '-'*28, '-'*4, '-'*5, '-'*8]))
    new_trips = []
    for i, c in enumerate(clusters, 1):
        files_in = []
        for ds in c:
            files_in.extend(unmatched_dates[ds])
        size_mb = sum(f.stat().st_size for f in files_in) / (1 << 20)
        size_str = f"{size_mb / 1024:.1f}G" if size_mb >= 1024 else f"{size_mb:.0f}M"
        date_range = c[0] if c[0] == c[-1] else f"{c[0]} ~ {c[-1]}"
        days = (date.fromisoformat(c[-1]) - date.fromisoformat(c[0])).days + 1
        print(f"{i:>3}  {date_range:<28}  {days:>4}  {len(files_in):>5}  {size_str:>8}")
        new_trips.append({'index': i, 'start': c[0], 'end': c[-1], 'days': days,
                          'n_photos': len(files_in), 'size_mb': round(size_mb, 0), 'dates': c})

    out = ROOT / 'photo_new_trips_proposal.json'
    out.write_text(json.dumps(new_trips, ensure_ascii=False, indent=2))
    print(f"\n新行程提案已保存: {out.name}")


if __name__ == '__main__':
    main()
