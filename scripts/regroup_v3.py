#!/usr/bin/env python3
"""
按 EXIF 日期归类素材到 trips/{YYYYMM}-{label}/{视频|照片}/MM-DD-NNN.ext

  - 文件夹命名 YYYYMM-地点（按时间排序）
  - TRIPS_DEF 由用户自定义
  - 单一类型（仅视频或仅照片）→ 不创建子文件夹，直接放 trip 文件夹下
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

ROOT = Path(os.environ.get("TRIPS_PARENT", str(Path.home() / "Desktop")))
TRIPS = ROOT / "trips"
PHOTO_CACHE = ROOT / ".photo_meta_cache.json"

VIDEO_EXTS = {'.mp4', '.mov'}
PHOTO_EXTS = {'.jpg', '.jpeg', '.png', '.heic', '.heif', '.dng', '.nef', '.livp', '.cr2', '.arw', '.raf', '.tif', '.tiff', '.bmp'}

# =============================================================================
# TRIPS_DEF: 你的行程定义。每条 (起始日期, 结束日期, 标签)
# folder 名 = f"{YYYYMM}-{label}"，按你实际旅行编辑
#
# 示例（删除/替换成你自己的）：
TRIPS_DEF = [
    # (date(2024, 5,  1), date(2024, 5,  4),  'TripA'),
    # (date(2024, 10, 1), date(2024, 10, 6),  'TripB'),
    # (date(2025, 5,  1), date(2025, 5,  4),  'Vacation-Part1'),
    # (date(2025, 5,  5), date(2025, 5, 11),  'Vacation-Part2'),
]
# =============================================================================
UNKNOWN_FOLDER = '99-未知-待归类'

# 已重命名过但年份信息丢失的文件 → 在这里手动补救（可选）
HARDCODED_99_DATES = {
    # '01-27_001.mp4': date(2026, 1, 27),
}


def trip_folder_for(d: date):
    for start, end, label in TRIPS_DEF:
        if start <= d <= end:
            return f"{start.year:04d}{start.month:02d}-{label}"
    return UNKNOWN_FOLDER


def date_from_video_name(name):
    pats = [
        r'^DJI_(\d{4})(\d{2})(\d{2})\d{6}',
        r'^dji_(?:mimo|fly|export)_(\d{4})(\d{2})(\d{2})_\d{6}',
        r'^VID(\d{4})(\d{2})(\d{2})\d{6}',
        r'^VIDEO_(\d{4})(\d{2})(\d{2})_\d+',
        r'^Record_(\d{4})-(\d{2})-(\d{2})',
        r'^lv_\d+_(\d{4})(\d{2})(\d{2})\d{6}',
    ]
    for p in pats:
        m = re.match(p, name)
        if m:
            try: return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError: pass
    m = re.match(r'^compose_video_(\d{13})', name)
    if m:
        try: return datetime.fromtimestamp(int(m.group(1))/1000, tz=timezone.utc).date()
        except (ValueError, OSError): pass
    return None


def date_from_photo_name(name):
    pats = [
        r'^dji_(?:fly|mimo|export)_(\d{4})(\d{2})(\d{2})_\d{6}',
        r'^dji_export_photo_(\d{4})(\d{2})(\d{2})\d+',
        r'^dji_export_(\d{4})(\d{2})(\d{2})_photo_\d+',
        r'^DJI_(\d{4})(\d{2})(\d{2})\d{6}',
        r'^IMG_(\d{4})(\d{2})(\d{2})_\d+',
        r'^IMG_(\d{4})(\d{2})(\d{2})\d+',
        r'^PXL_(\d{4})(\d{2})(\d{2})_\d+',
        r'^Screenshot_(\d{4})-(\d{2})-(\d{2})',
        r'^(\d{4})-(\d{2})-(\d{2})[_\s]\d+',
        r'^(\d{4})(\d{2})(\d{2})_\d+',
    ]
    for p in pats:
        m = re.match(p, name)
        if m:
            try: return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError: pass
    m = re.match(r'^mmexport(\d{13})', name)
    if m:
        try: return datetime.fromtimestamp(int(m.group(1))/1000, tz=timezone.utc).date()
        except (ValueError, OSError): pass
    return None


def date_from_sips(path: Path):
    """EXIF 兜底（macOS sips）"""
    try:
        out = subprocess.check_output(
            ['sips', '-g', 'creation', str(path)],
            stderr=subprocess.DEVNULL, text=True, timeout=8,
        )
        m = re.search(r'creation:\s*(\d{4}):(\d{2}):(\d{2})', out)
        if m:
            try: return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError: pass
    except Exception:
        pass
    return None


def date_from_renamed_file(name, current_path):
    """从 MM-DD-NNN 或 MM-DD_NNN 文件名 + 父/祖父文件夹推年份；跨年 trip 自动调整"""
    m = re.match(r'^(\d{2})-(\d{2})[-_]\d{3}\.\w+$', name, re.IGNORECASE)
    if not m:
        m2 = re.match(r'^(\d{4})-(\d{2})-(\d{2})[-_]\d{3}\.', name)
        if m2:
            try: return date(int(m2.group(1)), int(m2.group(2)), int(m2.group(3)))
            except ValueError: return None
        return None
    mm, dd = int(m.group(1)), int(m.group(2))

    def adjust_for_crossing(year, folder_month):
        if mm < folder_month and folder_month >= 11:
            return year + 1
        return year

    for parent in [current_path.parent, current_path.parent.parent]:
        if parent is None or parent == TRIPS:
            continue
        # 旧式 NN_xxx_YYYY-MM
        fy = re.search(r'_(\d{4})-(\d{2})$', parent.name)
        if fy:
            year, fmonth = int(fy.group(1)), int(fy.group(2))
            try: return date(adjust_for_crossing(year, fmonth), mm, dd)
            except ValueError: pass
        # YYYY-MM-DD_xxx 或 YYYY-MM_xxx
        fy2 = re.match(r'^(\d{4})-(\d{2})(?:-\d{2})?_', parent.name)
        if fy2:
            year, fmonth = int(fy2.group(1)), int(fy2.group(2))
            try: return date(adjust_for_crossing(year, fmonth), mm, dd)
            except ValueError: pass
        # 新格式 YYYYMM-xxx
        fy3 = re.match(r'^(\d{4})(\d{2})-', parent.name)
        if fy3:
            year, fmonth = int(fy3.group(1)), int(fy3.group(2))
            try: return date(adjust_for_crossing(year, fmonth), mm, dd)
            except ValueError: pass
        # 用户手工建的额外 trip 文件夹（按需添加 → 假设固定年份）
        # 例: if parent.name in {'MyTripA', 'MyTripB'}: return date(2025, mm, dd)
    return None


def time_from_name(name):
    pats = [
        r'^DJI_\d{8}(\d{2})(\d{2})(\d{2})',
        r'^dji_(?:mimo|fly|export)_\d{8}_(\d{2})(\d{2})(\d{2})',
        r'^dji_export_photo_\d{8}(\d{2})(\d{2})(\d{2})',
        r'^VID\d{8}(\d{2})(\d{2})(\d{2})',
        r'^VIDEO_\d{8}_(\d{2})(\d{2})(\d{2})',
        r'^IMG_\d{8}_(\d{2})(\d{2})(\d{2})',
        r'^IMG_\d{8}(\d{2})(\d{2})(\d{2})',
        r'^PXL_\d{8}_(\d{2})(\d{2})(\d{2})',
        r'^Record_\d{4}-\d{2}-\d{2}-(\d{2})-(\d{2})-(\d{2})',
        r'^lv_\d+_\d{8}(\d{2})(\d{2})(\d{2})',
    ]
    for p in pats:
        m = re.match(p, name)
        if m: return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.match(r'^compose_video_(\d{13})', name)
    if m:
        try:
            dt = datetime.fromtimestamp(int(m.group(1))/1000, tz=timezone.utc)
            return (dt.hour, dt.minute, dt.second)
        except (ValueError, OSError): pass
    m = re.match(r'^\d{2}-\d{2}[-_](\d{3})\.', name)
    if m: return (0, 0, int(m.group(1)))
    m = re.match(r'^\d{4}-\d{2}-\d{2}[-_](\d{3})\.', name)
    if m: return (0, 0, int(m.group(1)))
    return (0, 0, 0)


SKIP_TOP_DIRS = {"照片汇总"}  # trips/ 下要跳过的子目录


def collect_files():
    files = []
    for f in TRIPS.rglob('*'):
        if not f.is_file() or f.name.startswith('.') or f.name.startswith('__tmp_'):
            continue
        # 跳过 trips/<跳过的顶层>/...
        rel = f.relative_to(TRIPS)
        if rel.parts and rel.parts[0] in SKIP_TOP_DIRS:
            continue
        ext = f.suffix.lower()
        if ext in VIDEO_EXTS:
            files.append((f, 'video'))
        elif ext in PHOTO_EXTS:
            files.append((f, 'photo'))
    return files


def main():
    dry = '--dry' in sys.argv

    files = collect_files()
    print(f"扫描到 {len(files)} 个文件")

    photo_cache = json.loads(PHOTO_CACHE.read_text()) if PHOTO_CACHE.exists() else {}
    photo_basename_to_date = {}
    for p, info in photo_cache.items():
        if info.get('date'):
            photo_basename_to_date[Path(p).name] = info['date']

    plan = []
    no_date = []
    exif_pending = []  # (f, kind) 需要 EXIF 兜底

    for f, kind in files:
        d = None
        if kind == 'video':
            d = date_from_video_name(f.name)
        else:
            d = date_from_photo_name(f.name)
        if d is None:
            d = date_from_renamed_file(f.name, f)
        if d is None and kind == 'video' and ('99_' in f.parent.name or '99_' in f.parent.parent.name):
            d = HARDCODED_99_DATES.get(f.name)
        if d is None and kind == 'photo':
            ds = photo_basename_to_date.get(f.name)
            if ds:
                try: d = date.fromisoformat(ds)
                except ValueError: pass

        if d is None and kind == 'photo':
            exif_pending.append(f)
            continue
        if d is None:
            no_date.append((f, kind))
            continue

        plan.append({
            'src': f, 'date': d, 'sort_time': time_from_name(f.name),
            'target_folder': trip_folder_for(d), 'kind': kind, 'ext': f.suffix.lower(),
        })

    if exif_pending:
        print(f"用 EXIF (sips) 兜底 {len(exif_pending)} 张照片（并行 8 路）...")
        done = [0]
        def work(f):
            d = date_from_sips(f)
            done[0] += 1
            if done[0] % 100 == 0 or done[0] == len(exif_pending):
                print(f"  EXIF 进度 {done[0]}/{len(exif_pending)}", flush=True)
            return f, d
        with ThreadPoolExecutor(max_workers=8) as ex:
            for f, d in ex.map(work, exif_pending):
                if d:
                    plan.append({
                        'src': f, 'date': d, 'sort_time': (0, 0, 0),
                        'target_folder': trip_folder_for(d), 'kind': 'photo', 'ext': f.suffix.lower(),
                    })
                else:
                    no_date.append((f, 'photo'))

    if no_date:
        print(f"⚠ 无日期 {len(no_date)} 个 → 99")
        for f, kind in no_date:
            plan.append({'src': f, 'date': None, 'sort_time': (0, 0, 0),
                         'target_folder': UNKNOWN_FOLDER,
                         'kind': kind, 'ext': f.suffix.lower()})

    # 决定每个 trip 是否需要子文件夹（既有视频又有照片才分子文件夹）
    by_folder_kinds = defaultdict(set)
    for item in plan:
        by_folder_kinds[item['target_folder']].add(item['kind'])
    has_subfolder = {f: (len(kinds) > 1) for f, kinds in by_folder_kinds.items()}

    # 按 (folder, kind, date) 排序、编号
    grouped = defaultdict(list)
    for item in plan:
        sub = ('视频' if item['kind'] == 'video' else '照片') if has_subfolder[item['target_folder']] else None
        grouped[(item['target_folder'], sub, item['kind'])].append(item)

    moves = []
    # 每个 (folder, kind) 单独编序号（不混合）
    counters = defaultdict(lambda: defaultdict(int))  # (folder, kind) → date → seq
    # 但是要按 (folder, kind) 整体排序后编号
    folder_kind_items = defaultdict(list)
    for (folder, sub, kind), items in grouped.items():
        folder_kind_items[(folder, kind)].extend([(item, sub) for item in items])

    for (folder, kind), items_subs in folder_kind_items.items():
        items_subs.sort(key=lambda x: (x[0]['date'] or date(2099,12,31), x[0]['sort_time'], x[0]['src'].name))
        is_unknown = (folder == UNKNOWN_FOLDER)
        for item, sub in items_subs:
            d = item['date']
            counters[(folder, kind)][d] += 1
            seq = counters[(folder, kind)][d]
            if d is None:
                new_name = f"unknown-{seq:03d}{item['ext']}"
            elif is_unknown:
                new_name = f"{d.year:04d}-{d.month:02d}-{d.day:02d}-{seq:03d}{item['ext']}"
            else:
                new_name = f"{d.month:02d}-{d.day:02d}-{seq:03d}{item['ext']}"
            if sub:
                final_dst = TRIPS / folder / sub / new_name
            else:
                final_dst = TRIPS / folder / new_name
            moves.append((item['src'], final_dst))

    # 唯一性
    target_set = set()
    dups = []
    for _, dst in moves:
        s = str(dst)
        if s in target_set: dups.append(s)
        target_set.add(s)
    if dups:
        print(f"\n✗ 终名重复 {len(dups)}：")
        for d in dups[:5]: print(f"   {d}")
        sys.exit(1)

    # 摘要
    print(f"\n=== 最终计划 ===")
    summary = defaultdict(lambda: defaultdict(int))
    for _, dst in moves:
        rel = dst.relative_to(TRIPS)
        if len(rel.parts) > 2:
            summary[rel.parts[0]][rel.parts[1]] += 1
        else:
            summary[rel.parts[0]]['_'] += 1
    for folder in sorted(summary):
        parts = []
        for sub, c in sorted(summary[folder].items()):
            parts.append(f"{c}" if sub == '_' else f"{sub}={c}")
        total = sum(summary[folder].values())
        print(f"  {folder}: {total} ({', '.join(parts)})")
    print(f"\n合计: {len(moves)}")

    if dry:
        print("\n[预览] 去掉 --dry 即正式执行。")
        return

    # Phase 1
    print(f"\n=== Phase 1: 临时名 ===")
    temp_pairs = []
    failed = []
    for i, (src, final_dst) in enumerate(moves, 1):
        try:
            final_dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = final_dst.parent / f"__tmp_{i:06d}__{src.name}"
            if tmp.exists():
                failed.append((src, tmp, 'tmp占用')); continue
            expected = src.stat().st_size
            shutil.move(str(src), str(tmp))
            if not tmp.exists() or tmp.stat().st_size != expected:
                failed.append((src, tmp, 'size不一致')); continue
            temp_pairs.append((tmp, final_dst))
        except Exception as e:
            failed.append((src, None, f'{type(e).__name__}: {e}'))
        if i % 200 == 0 or i == len(moves):
            print(f"  {i}/{len(moves)} (失败 {len(failed)})")

    if failed:
        print(f"\n✗ Phase 1 失败 {len(failed)}：")
        for src, tmp, r in failed[:10]: print(f"   {src} - {r}")
        sys.exit(1)

    # Phase 2
    print(f"\n=== Phase 2: 终名 ===")
    p2_failed = []
    for i, (tmp, final_dst) in enumerate(temp_pairs, 1):
        try:
            if final_dst.exists():
                p2_failed.append((tmp, final_dst, '终目标已存在')); continue
            expected = tmp.stat().st_size
            shutil.move(str(tmp), str(final_dst))
            if not final_dst.exists() or final_dst.stat().st_size != expected:
                p2_failed.append((tmp, final_dst, '验证失败'))
        except Exception as e:
            p2_failed.append((tmp, final_dst, f'{type(e).__name__}: {e}'))
        if i % 200 == 0 or i == len(temp_pairs):
            print(f"  {i}/{len(temp_pairs)} (失败 {len(p2_failed)})")

    if p2_failed:
        print(f"\n✗ Phase 2 失败 {len(p2_failed)}：")
        for tmp, dst, r in p2_failed[:10]: print(f"   {tmp} → {dst}  {r}")
    else:
        print(f"\n✓ {len(moves)} 个文件全部归位 + 重命名成功")

    # 清理空文件夹
    print(f"\n=== 清理空文件夹 ===")
    for sub in sorted(TRIPS.rglob('*'), reverse=True):
        if sub.is_dir():
            non_hidden = [p for p in sub.iterdir() if not p.name.startswith('.')]
            if not non_hidden:
                print(f"  删除: {sub.relative_to(TRIPS)}")
                shutil.rmtree(sub)


if __name__ == '__main__':
    main()
