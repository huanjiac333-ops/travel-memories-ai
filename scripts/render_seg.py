#!/usr/bin/env python3
"""
统一的 segment 渲染函数 - 给所有 highlight 脚本用。
修复:
  1. -ss 放 -i 后面 → 音画同步
  2. 强制统一音频规格 (48k/stereo/aac)，无音轨则生成静音
"""
import subprocess
import json
from pathlib import Path

CANVAS_W, CANVAS_H = 3840, 2160
BLUR_SIGMA = 30


def get_dim_and_audio(p: Path):
    """返回 (display_w, display_h, has_audio)"""
    out = subprocess.check_output(
        ['ffprobe','-v','error','-show_streams','-of','json', str(p)],
        text=True)
    data = json.loads(out)
    vs = next((s for s in data['streams'] if s['codec_type']=='video'), None)
    has_audio = any(s['codec_type']=='audio' for s in data['streams'])
    if not vs: return None, None, has_audio
    w, h = vs['width'], vs['height']
    rot = 0
    for sd in vs.get('side_data_list', []):
        if 'rotation' in sd: rot = sd['rotation']
    if rot in (90,-90,270): w, h = h, w
    return w, h, has_audio


def render_segment(src: Path, ss: float, dur: float, out: Path,
                   canvas_w=CANVAS_W, canvas_h=CANVAS_H, crf=18):
    """切一段 → 4K 横屏画布(竖屏加模糊填充) → H.264 + AAC 48k stereo"""
    w, h, has_audio = get_dim_and_audio(src)
    if w is None: return False, "无视频流"
    is_v = h > w

    # 自动夹取 ss + dur
    actual_dur = float(subprocess.check_output(
        ['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0', str(src)],
        text=True).strip())
    if ss + dur > actual_dur - 0.1:
        ss = max(0, actual_dur - dur - 0.1)
        dur = min(dur, actual_dur - ss - 0.05)

    if is_v:
        vf = (f"split[main][bg];[main]scale=-2:{canvas_h}[m];"
              f"[bg]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase,"
              f"crop={canvas_w}:{canvas_h},gblur=sigma={BLUR_SIGMA}[b];[b][m]overlay=(W-w)/2:0")
    else:
        vf = (f"scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=decrease,"
              f"pad={canvas_w}:{canvas_h}:(ow-iw)/2:(oh-ih)/2")

    # 关键: -ss 在 -i 后 (精确解码 seek, 音画同步)
    cmd = ['ffmpeg', '-y', '-i', str(src), '-ss', str(ss), '-t', str(dur),
           '-vf', vf,
           '-c:v', 'libx264', '-preset', 'medium', '-crf', str(crf), '-pix_fmt', 'yuv420p',
           '-r', '60']

    if has_audio:
        cmd += ['-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2']
    else:
        # 生成同长度静音
        cmd = (['ffmpeg', '-y', '-i', str(src), '-ss', str(ss), '-t', str(dur),
                '-f', 'lavfi', '-t', str(dur), '-i', f'anullsrc=r=48000:cl=stereo',
                '-vf', vf,
                '-c:v', 'libx264', '-preset', 'medium', '-crf', str(crf), '-pix_fmt', 'yuv420p',
                '-r', '60',
                '-c:a', 'aac', '-b:a', '192k',
                '-map', '0:v:0', '-map', '1:a:0', '-shortest'])

    cmd += ['-movflags', '+faststart', str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode == 0, (r.stderr.split(chr(10))[-2] if r.returncode != 0 else f"{'V' if is_v else 'H'} {'with-audio' if has_audio else 'silent-pad'}")


def concat_segments(seg_paths: list, out: Path):
    """无损拼接已经规格统一的段"""
    list_file = out.parent / '_concat_list.txt'
    list_file.write_text('\n'.join(f"file '{p}'" for p in seg_paths))
    cmd = ['ffmpeg','-y','-f','concat','-safe','0','-i',str(list_file),'-c','copy', str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    list_file.unlink(missing_ok=True)
    return r.returncode == 0, r.stderr[-300:] if r.returncode != 0 else "ok"


def add_bgm(video_in: Path, bgm: Path, video_out: Path,
            bgm_vol: float = 0.3, orig_vol: float = 0.4):
    """给视频混入 BGM (循环到视频长度)。视频流不重编码，仅重做音频。"""
    cmd = ['ffmpeg', '-y',
           '-i', str(video_in),
           '-stream_loop', '-1', '-i', str(bgm),
           '-filter_complex',
           f'[0:a]volume={orig_vol}[orig];'
           f'[1:a]volume={bgm_vol},afade=t=in:st=0:d=1.5,afade=t=out:st={9999}:d=2[bgm];'
           f'[orig][bgm]amix=inputs=2:duration=first:dropout_transition=0[a]',
           '-map', '0:v', '-map', '[a]',
           '-c:v', 'copy',
           '-c:a', 'aac', '-b:a', '192k',
           '-shortest',
           str(video_out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode == 0, r.stderr[-300:] if r.returncode != 0 else "ok"
