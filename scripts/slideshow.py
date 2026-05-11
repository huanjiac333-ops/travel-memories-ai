#!/usr/bin/env python3
"""
照片 slideshow 生成器：
  1. pHash 去重（hamming < 5 算近似）
  2. 文件大小过滤（< 100KB 跳过）
  3. 按文件名时间序均匀采样
  4. 每张 ken burns 2.8s
  5. 横屏 4K 画布，竖屏图加模糊填充
"""
import subprocess
import shutil
import sys
import re
from pathlib import Path

CANVAS_W, CANVAS_H = 3840, 2160
PHOTO_DUR = 2.8
BLUR_SIGMA = 30
CRF = 18
PHOTO_EXTS = {'.jpg','.jpeg','.png','.heic','.dng'}


def phash(p: Path):
    """ffmpeg → 8x8 灰度 → 平均哈希 (64 bits)"""
    try:
        out = subprocess.run(
            ['ffmpeg', '-loglevel', 'error', '-i', str(p),
             '-vf', 'scale=8:8,format=gray',
             '-f', 'rawvideo', '-pix_fmt', 'gray', '-'],
            capture_output=True, timeout=10)
        if len(out.stdout) != 64: return None
        pixels = list(out.stdout)
        avg = sum(pixels) / 64
        bits = 0
        for i, p in enumerate(pixels):
            if p >= avg: bits |= (1 << i)
        return bits
    except Exception:
        return None


def hamming(a, b):
    return bin(a ^ b).count('1')


def get_dim(p: Path):
    out = subprocess.check_output(
        ['ffprobe','-v','error','-select_streams','v:0',
         '-show_entries','stream=width,height','-of','csv=p=0', str(p)],
        text=True).strip()
    parts = out.split(',')
    return int(parts[0]), int(parts[1])


def select_photos(photo_dir: Path, target_n: int = 20, min_size_kb: int = 100):
    """选片: pHash 去重 → 质量过滤 → 时间均匀采样"""
    all_photos = sorted([p for p in photo_dir.iterdir() if p.is_file()
                         and p.suffix.lower() in PHOTO_EXTS and not p.name.startswith('.')])

    print(f"  原始 {len(all_photos)} 张")

    # 文件大小过滤
    sized = [p for p in all_photos if p.stat().st_size >= min_size_kb * 1024]
    print(f"  ≥{min_size_kb}KB: {len(sized)}")

    if len(sized) <= target_n:
        return sized

    # pHash 去重
    print(f"  并行 pHash {len(sized)} 张...")
    from concurrent.futures import ThreadPoolExecutor
    hashes = {}
    done = [0]
    def work(p):
        h = phash(p)
        done[0] += 1
        if done[0] % 100 == 0 or done[0] == len(sized):
            print(f"    进度 {done[0]}/{len(sized)}", flush=True)
        return p, h

    with ThreadPoolExecutor(max_workers=8) as ex:
        for p, h in ex.map(work, sized):
            if h is not None:
                hashes[p] = h

    # 贪心去重: 遍历, 与已选中的所有比较, < 5 则跳过
    kept = []
    kept_hashes = []
    for p in sized:
        h = hashes.get(p)
        if h is None: continue
        is_dup = any(hamming(h, kh) < 5 for kh in kept_hashes)
        if not is_dup:
            kept.append(p)
            kept_hashes.append(h)
    print(f"  pHash 去重后: {len(kept)}")

    if len(kept) <= target_n:
        return kept

    # 均匀采样
    step = len(kept) / target_n
    sampled = [kept[int(i * step)] for i in range(target_n)]
    print(f"  均匀采样 → {len(sampled)} 张")
    return sampled


def render_photo(p: Path, out: Path):
    """单张照片渲成 ken burns 2.8s 4K 横屏视频"""
    try:
        w, h = get_dim(p)
    except Exception:
        return False
    is_v = h > w

    if is_v:
        # 竖屏：主体居中 + 模糊背景
        vf = (
            f"format=rgba,split[main][bg];"
            f"[main]scale=-2:{CANVAS_H}[m];"
            f"[bg]scale={CANVAS_W}:{CANVAS_H}:force_original_aspect_ratio=increase,"
            f"crop={CANVAS_W}:{CANVAS_H},gblur=sigma={BLUR_SIGMA}[b];"
            f"[b][m]overlay=(W-w)/2:0,"
            # ken burns: 在合成后再做 zoompan
            f"zoompan=z='min(1.0+0.0008*on,1.13)':d={int(60*PHOTO_DUR)}:s={CANVAS_W}x{CANVAS_H}:fps=60:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        )
    else:
        vf = (
            f"scale={CANVAS_W}:{CANVAS_H}:force_original_aspect_ratio=decrease,"
            f"pad={CANVAS_W}:{CANVAS_H}:(ow-iw)/2:(oh-ih)/2,"
            f"zoompan=z='min(1.0+0.0008*on,1.13)':d={int(60*PHOTO_DUR)}:s={CANVAS_W}x{CANVAS_H}:fps=60:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        )

    cmd = [
        'ffmpeg','-y','-loop','1','-framerate','60','-i', str(p),
        '-f','lavfi','-t', str(PHOTO_DUR), '-i', 'anullsrc=r=48000:cl=stereo',
        '-vf', vf,
        '-t', str(PHOTO_DUR),
        '-c:v','libx264','-preset','medium','-crf', str(CRF),'-pix_fmt','yuv420p',
        '-c:a','aac','-b:a','192k',
        '-map', '0:v', '-map', '1:a',
        '-movflags','+faststart',
        str(out)
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode == 0


def make_slideshow(photo_dir: Path, target_n: int, out: Path, tmp: Path):
    if tmp.exists(): shutil.rmtree(tmp)
    tmp.mkdir(parents=True)

    selected = select_photos(photo_dir, target_n)
    if not selected:
        print(f"  无可用照片")
        return False

    print(f"\n  渲染 {len(selected)} 张照片为 ken burns 2.8s 视频...")
    seg_paths = []
    for i, p in enumerate(selected, 1):
        out_seg = tmp / f"photo_{i:03d}.mp4"
        if render_photo(p, out_seg):
            seg_paths.append(out_seg)
            if i % 5 == 0 or i == len(selected):
                print(f"    {i}/{len(selected)}", flush=True)

    # 拼接
    list_file = tmp / 'concat.txt'
    list_file.write_text('\n'.join(f"file '{p}'" for p in seg_paths))
    cmd = ['ffmpeg','-y','-f','concat','-safe','0','-i',str(list_file),'-c','copy', str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode == 0:
        sz = out.stat().st_size / (1<<20)
        d = float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0', str(out)], text=True).strip())
        print(f"  ✓ slideshow: {sz:.0f}MB · {d:.1f}s ({len(seg_paths)} 张)")
        return True
    else:
        print(f"  ✗ 拼接失败: {r.stderr[-300:]}")
        return False


def append_to_highlights(video_path: Path, slideshow_path: Path, out_path: Path):
    """视频 + 0.5s 黑场 + slideshow → 最终成片"""
    tmp = video_path.parent / "__tmp_black.mp4"
    # 生成 0.5s 黑场（同规格 4K 60fps 静音）
    cmd = ['ffmpeg','-y',
           '-f','lavfi','-i','color=black:s=3840x2160:r=60:d=0.5',
           '-f','lavfi','-i','anullsrc=r=48000:cl=stereo:d=0.5',
           '-c:v','libx264','-preset','medium','-crf','18','-pix_fmt','yuv420p',
           '-c:a','aac','-b:a','192k','-shortest', str(tmp)]
    subprocess.run(cmd, capture_output=True)

    list_file = video_path.parent / "__concat_final.txt"
    list_file.write_text(f"file '{video_path}'\nfile '{tmp}'\nfile '{slideshow_path}'\n")
    cmd = ['ffmpeg','-y','-f','concat','-safe','0','-i', str(list_file),'-c','copy', str(out_path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    list_file.unlink(missing_ok=True)
    tmp.unlink(missing_ok=True)
    return r.returncode == 0


if __name__ == '__main__':
    # 命令行: slideshow.py <trip 文件夹路径> <目标张数>
    if len(sys.argv) < 2:
        print("用法: slideshow.py <trip 文件夹> [目标张数=20]")
        sys.exit(1)
    trip = Path(sys.argv[1])
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    photo_dir = trip / "照片"
    if not photo_dir.exists():
        print(f"无照片文件夹: {photo_dir}")
        sys.exit(1)
    video_path = trip / "highlights.mp4"
    if not video_path.exists():
        print(f"无视频: {video_path}")
        sys.exit(1)
    slideshow = trip / "_slideshow.mp4"
    final = trip / "highlights_with_photos.mp4"
    tmp = Path(f"/tmp/slideshow_{trip.name}")
    print(f"=== {trip.name} 照片选片 ===")
    if make_slideshow(photo_dir, n, slideshow, tmp):
        print(f"\n=== 拼接 视频 + slideshow ===")
        if append_to_highlights(video_path, slideshow, final):
            sz = final.stat().st_size / (1<<20)
            d = float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0', str(final)], text=True).strip())
            print(f"\n✓ {final.name}  {sz:.0f}MB · {d:.1f}s ({d/60:.1f}分)")
