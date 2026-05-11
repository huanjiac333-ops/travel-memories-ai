#!/usr/bin/env python3
"""逐个文件 MD5 校验，确认复制无损。

用法: python3 ~/scripts/verify_copy.py <源文件夹> <目标文件夹>
"""
import hashlib
import sys
from pathlib import Path

VIDEO_EXTS = {'.mp4', '.mov', '.m4v', '.mkv', '.avi', '.hevc', '.insv', '.3gp', '.webm'}


def md5(p: Path) -> str:
    h = hashlib.md5()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def collect(root: Path, exclude_organized: bool) -> dict:
    out = {}
    for p in root.rglob('*'):
        if not p.is_file():
            continue
        if p.suffix.lower() not in VIDEO_EXTS:
            continue
        if p.name.startswith('.'):
            continue
        if exclude_organized and 'organized' in p.parts:
            continue
        out[p.name] = p
    return out


def main():
    src = Path(sys.argv[1]).expanduser().resolve()
    dst = Path(sys.argv[2]).expanduser().resolve()

    src_files = collect(src, exclude_organized=True)
    dst_files = collect(dst, exclude_organized=False)

    missing = sorted(set(src_files) - set(dst_files))
    extra = sorted(set(dst_files) - set(src_files))
    common = sorted(set(src_files) & set(dst_files))

    print(f"源 {len(src_files)} 个，目标 {len(dst_files)} 个，共有 {len(common)} 个")
    if missing:
        print(f"目标缺少 {len(missing)} 个: {missing[:5]}{'...' if len(missing) > 5 else ''}")
    if extra:
        print(f"目标多出 {len(extra)} 个: {extra[:5]}{'...' if len(extra) > 5 else ''}")

    ok = bad = 0
    for i, name in enumerate(common, 1):
        s = md5(src_files[name])
        d = md5(dst_files[name])
        if s == d:
            ok += 1
        else:
            bad += 1
            print(f"\n✗ {name} src={s[:8]} dst={d[:8]}")
        print(f"\r[{i}/{len(common)}] 通过 {ok} 失败 {bad}", end='', flush=True)
    print()

    if bad == 0 and not missing:
        print(f"\n✓ 全部 {ok} 个文件 MD5 一致，可以安全删除原件")
        sys.exit(0)
    else:
        print(f"\n✗ 有差异（缺失 {len(missing)}，损坏 {bad}），不要删除原件")
        sys.exit(1)


if __name__ == '__main__':
    main()
