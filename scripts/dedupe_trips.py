#!/usr/bin/env python3
"""
扫描 trips/ 找重复文件（同 MD5）。

策略:
  1. 按文件大小分组（不同大小一定不重复，省 MD5 计算）
  2. 同大小的组算 MD5
  3. 同 MD5 = 真重复
  4. 输出报告 + 可选移动到 __重复__/ 子文件夹（不删，等用户确认）

用法:
  python3 ~/scripts/dedupe_trips.py            # 只扫描 + 报告
  python3 ~/scripts/dedupe_trips.py --move     # 把重复文件移到 trips/__重复__/
"""
import os
import sys
import hashlib
import shutil
from pathlib import Path
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

TRIPS = Path(os.environ.get("TRIPS_ROOT", str(Path.home() / "Desktop/trips")))
DUP_DIR = TRIPS / "__重复__"


def md5(p: Path) -> str:
    h = hashlib.md5()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    do_move = '--move' in sys.argv

    files = []
    for f in TRIPS.rglob('*'):
        if not f.is_file() or f.name.startswith('.'):
            continue
        # 跳过 __重复__/ 自己
        rel = f.relative_to(TRIPS)
        if rel.parts and rel.parts[0] == '__重复__':
            continue
        files.append(f)

    print(f"扫描 {len(files)} 个文件\n")

    # Step 1: 按大小分组
    by_size = defaultdict(list)
    for f in files:
        try:
            by_size[f.stat().st_size].append(f)
        except OSError:
            pass

    suspect_groups = [g for g in by_size.values() if len(g) > 1]
    suspect_files = sum(len(g) for g in suspect_groups)
    print(f"按大小分组: {len(suspect_groups)} 组同大小，共 {suspect_files} 个文件待 MD5 验证")

    if not suspect_groups:
        print("✓ 无任何同大小文件，无需 MD5")
        return

    # Step 2: MD5 验证
    print(f"\n并行计算 MD5（8 路）...")
    done = [0]
    md5_cache = {}

    def work(f):
        try:
            h = md5(f)
        except Exception:
            h = None
        done[0] += 1
        if done[0] % 100 == 0 or done[0] == suspect_files:
            print(f"  MD5 进度 {done[0]}/{suspect_files}", flush=True)
        return f, h

    all_suspects = [f for g in suspect_groups for f in g]
    with ThreadPoolExecutor(max_workers=8) as ex:
        for f, h in ex.map(work, all_suspects):
            if h:
                md5_cache[f] = h

    # Step 3: 找真重复
    by_md5 = defaultdict(list)
    for f, h in md5_cache.items():
        by_md5[h].append(f)
    dup_groups = [g for g in by_md5.values() if len(g) > 1]

    if not dup_groups:
        print("\n✓ 没有真正的重复文件")
        return

    total_dup = sum(len(g) - 1 for g in dup_groups)  # 每组保留 1 个
    total_size = sum(g[0].stat().st_size * (len(g) - 1) for g in dup_groups)
    print(f"\n=== 发现 {len(dup_groups)} 组重复，共 {total_dup} 个多余文件，可释放 {total_size/(1<<30):.2f} GB ===\n")

    # 排序：按 trip 文件夹 + 文件名
    dup_groups.sort(key=lambda g: str(g[0]))

    # 打印明细（前 30 组）
    for i, group in enumerate(dup_groups[:30], 1):
        size_mb = group[0].stat().st_size / (1<<20)
        print(f"组 {i}  ({size_mb:.1f}M, {len(group)} 份):")
        for f in group:
            print(f"   {f.relative_to(TRIPS)}")
    if len(dup_groups) > 30:
        print(f"\n... 还有 {len(dup_groups) - 30} 组")

    if not do_move:
        print(f"\n[只读模式] 加 --move 把每组多余的移到 {DUP_DIR.relative_to(TRIPS)}/")
        return

    # Step 4: 移动多余文件到 __重复__/
    print(f"\n=== 移动多余文件到 {DUP_DIR.name}/ ===")
    moved = 0
    for group in dup_groups:
        # 选保留: 路径最短/字典序最小作为"保留"
        group.sort(key=lambda p: (len(str(p)), str(p)))
        keeper = group[0]
        for dup in group[1:]:
            # 在 __重复__/ 下保留原相对路径
            rel = dup.relative_to(TRIPS)
            dst = DUP_DIR / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            # 防覆盖
            actual = dst
            i = 1
            while actual.exists():
                actual = dst.parent / f"{dst.stem}_{i}{dst.suffix}"
                i += 1
            try:
                shutil.move(str(dup), str(actual))
                moved += 1
            except Exception as e:
                print(f"  ✗ {dup}: {e}")

    print(f"✓ 移动 {moved} 个文件到 {DUP_DIR.name}/")
    print(f"   保留的是每组路径最短/字典序最小的那个")
    print(f"   验完没问题就可以整个删 {DUP_DIR}")


if __name__ == '__main__':
    main()
