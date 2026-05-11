#!/usr/bin/env python3
"""扫描视频，按"连续日期段"聚类成行程，输出每段行程的日期范围、视频数、来源文件夹。

并行 ffprobe + 元数据缓存到 .video_meta_cache.json，重复跑很快。

用法:
  python3 ~/scripts/scan_trips.py <根文件夹>                # 默认 14 天间隔切分
  python3 ~/scripts/scan_trips.py <根文件夹> --gap 21       # 自定义间隔（天）
"""
import sys
import re
import json
import subprocess
from pathlib import Path
from datetime import datetime, timezone
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

VIDEO_EXTS = {'.mp4', '.mov', '.m4v', '.avi', '.mkv', '.hevc', '.insv', '.3gp', '.webm'}
DJI_NAME_RE = re.compile(r'DJI_(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})')


def ffprobe_tags(path: Path) -> dict:
    try:
        out = subprocess.check_output(
            ['ffprobe', '-v', 'error', '-show_format', '-of', 'json', str(path)],
            stderr=subprocess.DEVNULL, text=True, timeout=30,
        )
        return json.loads(out).get('format', {}).get('tags', {}) or {}
    except Exception:
        return {}


def get_date_iso(path: Path) -> str:
    tags = ffprobe_tags(path)
    apple_date = tags.get('com.apple.quicktime.creationdate')
    if apple_date:
        for fmt in ('%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%dT%H:%M:%S.%f%z'):
            try:
                return datetime.strptime(apple_date, fmt).date().isoformat()
            except ValueError:
                continue
    ct = tags.get('creation_time')
    if ct:
        try:
            return datetime.strptime(ct[:19], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc).date().isoformat()
        except ValueError:
            pass
    m = DJI_NAME_RE.search(path.name)
    if m:
        try:
            y, mo, d, h, mi, s = (int(x) for x in m.groups())
            return datetime(y, mo, d, h, mi, s).date().isoformat()
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()


def collect_files(root: Path) -> list:
    return [
        p for p in root.rglob('*')
        if p.is_file()
        and p.suffix.lower() in VIDEO_EXTS
        and 'organized' not in p.parts
        and 'trips' not in p.parts
        and not p.name.startswith('.')
    ]


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    root = Path(sys.argv[1]).expanduser().resolve()
    gap_days = 14
    if '--gap' in sys.argv:
        gap_days = int(sys.argv[sys.argv.index('--gap') + 1])

    files = collect_files(root)
    print(f"扫描到 {len(files)} 个视频")

    cache_path = root / '.video_meta_cache.json'
    cache = {}
    if cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text())
        except Exception:
            cache = {}
    print(f"缓存命中：{sum(1 for f in files if str(f) in cache)} / {len(files)}")

    todo = [f for f in files if str(f) not in cache]
    if todo:
        print(f"用 ffprobe 读 {len(todo)} 个新文件（并行 8 路）...")
        done = [0]
        total = len(todo)

        def work(p):
            d = get_date_iso(p)
            done[0] += 1
            if done[0] % 20 == 0 or done[0] == total:
                print(f"  进度 {done[0]}/{total}", flush=True)
            return str(p), d

        with ThreadPoolExecutor(max_workers=8) as ex:
            for path_str, date_iso in ex.map(work, todo):
                cache[path_str] = date_iso
        cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2))
        print(f"缓存已保存：{cache_path.name}")

    # 分组
    by_date = defaultdict(list)
    for f in files:
        d = cache.get(str(f))
        if d:
            by_date[d].append(f)

    sorted_dates = sorted(by_date.keys())
    if not sorted_dates:
        print("没有可用日期")
        return

    # 聚类：相邻两天间隔 > gap_days 则切分
    clusters = []
    current = []
    for ds in sorted_dates:
        d = datetime.strptime(ds, '%Y-%m-%d').date()
        if not current:
            current.append(ds)
            continue
        last = datetime.strptime(current[-1], '%Y-%m-%d').date()
        if (d - last).days <= gap_days:
            current.append(ds)
        else:
            clusters.append(current)
            current = [ds]
    if current:
        clusters.append(current)

    print(f"\n按 {gap_days} 天间隔聚类，共 {len(clusters)} 段行程：\n")
    print(f"{'#':>3}  {'日期范围':<28}  {'天数':>4}  {'视频':>5}  {'大小':>8}  来源文件夹")
    print('  '.join(['-' * 3, '-' * 28, '-' * 4, '-' * 5, '-' * 8, '-' * 30]))

    trips_summary = []
    for i, c in enumerate(clusters, 1):
        n_videos = sum(len(by_date[d]) for d in c)
        size_bytes = sum(f.stat().st_size for d in c for f in by_date[d])
        size_gb = size_bytes / (1 << 30)
        size_str = f"{size_gb:.1f}G" if size_gb >= 1 else f"{size_bytes / (1 << 20):.0f}M"

        sources = sorted({f.relative_to(root).parts[0] for d in c for f in by_date[d]})
        src_str = ', '.join(sources)
        if len(src_str) > 30:
            src_str = src_str[:27] + '...'

        date_range = c[0] if c[0] == c[-1] else f"{c[0]} ~ {c[-1]}"
        days = (datetime.strptime(c[-1], '%Y-%m-%d').date() - datetime.strptime(c[0], '%Y-%m-%d').date()).days + 1
        print(f"{i:>3}  {date_range:<28}  {days:>4}  {n_videos:>5}  {size_str:>8}  {src_str}")

        trips_summary.append({
            'index': i,
            'start': c[0],
            'end': c[-1],
            'days': days,
            'n_videos': n_videos,
            'size_gb': round(size_gb, 2),
            'sources': sources,
            'dates': c,
        })

    out = root / 'trips_proposal.json'
    out.write_text(json.dumps(trips_summary, ensure_ascii=False, indent=2))
    print(f"\n行程提案已保存到：{out.name}")
    print("接下来给每段行程取一个名字，按这些名字建 trips/{YYYYMM}-{label}/ 文件夹。")


if __name__ == '__main__':
    main()
