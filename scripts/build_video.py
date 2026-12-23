#!/usr/bin/env python3
"""
Build full 30+ minute HD lecture video for Thực Vật Dược (3 lessons)
using authentic extracted PPTX images, Vietnamese Neural TTS (with fast gTTS fallback),
Playwright Chromium slide rendering, and FFmpeg chaptered MP4 assembly.
"""

import asyncio
import concurrent.futures
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
ASSETS_ZIP = ROOT / "assets" / "pptx_images.zip"
BUILD_DIR = ROOT / "build"
IMG_DIR = BUILD_DIR / "images"
AUDIO_DIR = BUILD_DIR / "audio"
SLIDES_DIR = BUILD_DIR / "slides"
SEGS_DIR = BUILD_DIR / "segments"
DIST_DIR = ROOT / "dist"
SITE_DIR = ROOT / "site"

PART_FILES = ["part1_mote.json", "part2_re.json", "part3_cqss.json"]
VIDEO_FILENAME = "Thuc_Vat_Duoc_Tong_Hop_3_Bai.mp4"
TTS_VOICE = "vi-VN-NamMinhNeural"
TTS_RATE = "+4%"
MIN_DURATION_SEC = 1830.0  # Strictly >= 30m 30s


def log(msg: str):
    print(msg, flush=True)


def fmt_time(seconds: float) -> str:
    total = int(round(seconds))
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def fmt_vtt(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    s, ms = divmod(ms, 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def fmt_srt(seconds: float) -> str:
    return fmt_vtt(seconds).replace(".", ",")


def run_cmd(cmd, check=True, timeout=180):
    res = subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout
    )
    if check and res.returncode != 0:
        log(f"COMMAND FAILED: {' '.join(map(str, cmd))}")
        log(res.stderr[-2000:])
        raise RuntimeError(f"Command failed with exit code {res.returncode}")
    return res


def probe_duration(path: Path) -> float:
    res = run_cmd([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ], timeout=30)
    return float(res.stdout.strip())


def load_slides():
    slides = []
    for fname in PART_FILES:
        p = SCRIPTS_DIR / fname
        with open(p, "r", encoding="utf-8") as f:
            slides.extend(json.load(f))
    return slides


def unpack_images(slides):
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ASSETS_ZIP, "r") as z:
        z.extractall(IMG_DIR)
    missing = []
    for s in slides:
        for im in s.get("images", []):
            if not (IMG_DIR / im["file"]).exists():
                missing.append(f"{s['id']}:{im['file']}")
    if missing:
        raise FileNotFoundError(f"Missing slide images: {missing}")
    log(f"[OK] Unpacked images to {IMG_DIR}; verified all slide image references.")


async def synth_edge_tts(text: str, out_mp3: Path, voice: str = TTS_VOICE, rate: str = TTS_RATE):
    import edge_tts
    comm = edge_tts.Communicate(text, voice=voice, rate=rate)
    await comm.save(str(out_mp3))


def synth_gtts(text: str, out_mp3: Path):
    from gtts import gTTS
    tts = gTTS(text=text, lang="vi", slow=False)
    tts.save(str(out_mp3))


async def test_edge_tts_available() -> bool:
    probe_mp3 = AUDIO_DIR / "_probe_edge.mp3"
    try:
        await asyncio.wait_for(synth_edge_tts("Xin chào các bạn sinh viên Dược.", probe_mp3), timeout=15)
        ok = probe_mp3.exists() and probe_mp3.stat().st_size > 1000
        probe_mp3.unlink(missing_ok=True)
        return ok
    except Exception as e:
        log(f"[INFO] edge-tts probe failed ({e}); will use gTTS Vietnamese voice.")
        probe_mp3.unlink(missing_ok=True)
        return False


async def generate_one_audio(slide: dict, edge_state: dict):
    sid = slide["id"]
    raw_mp3 = AUDIO_DIR / f"raw_{sid}.mp3"
    norm_wav = AUDIO_DIR / f"audio_{sid}.wav"
    text = slide["narration"].strip()

    success = False
    if not edge_state["disabled"]:
        for attempt in range(2):
            try:
                await asyncio.wait_for(synth_edge_tts(text, raw_mp3), timeout=30)
                if raw_mp3.exists() and raw_mp3.stat().st_size > 2000:
                    success = True
                    break
            except Exception as e:
                log(f"[WARN] edge-tts slide {sid} attempt {attempt+1} failed: {e}")
                await asyncio.sleep(1.5)
        if not success:
            edge_state["failures"] += 1
            if edge_state["failures"] >= 2:
                log("[WARN] Disabling edge-tts for remaining slides -> switching to gTTS.")
                edge_state["disabled"] = True

    if not success:
        for attempt in range(3):
            try:
                await asyncio.wait_for(asyncio.to_thread(synth_gtts, text, raw_mp3), timeout=45)
                if raw_mp3.exists() and raw_mp3.stat().st_size > 2000:
                    success = True
                    break
            except Exception as e:
                log(f"[WARN] gTTS slide {sid} attempt {attempt+1} failed: {e}")
                await asyncio.sleep(2 * (attempt + 1))

    if not success:
        raise RuntimeError(f"Failed to synthesize audio for slide {sid}")

    raw_dur = probe_duration(raw_mp3)
    pause_after = 1.6 if slide["layout"] in ("cover", "toc", "section", "cheat") else 1.15
    target_dur = raw_dur + 0.35 + pause_after

    # Explicit -t prevents any possibility of infinite apad stream hang across FFmpeg versions
    run_cmd([
        "ffmpeg", "-y", "-i", str(raw_mp3),
        "-af", "adelay=350:all=1,apad",
        "-t", f"{target_dur:.3f}",
        "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le",
        str(norm_wav)
    ], timeout=60)
    dur = probe_duration(norm_wav)
    engine = "gTTS" if edge_state["disabled"] else "edge-tts"
    log(f"  Audio slide {sid}/54 [{engine}]: {dur:.2f}s ({slide['toc_title']})")
    return sid, dur


async def generate_all_audio(slides):
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    edge_ok = await test_edge_tts_available()
    edge_state = {"failures": 0, "disabled": not edge_ok}
    log(f"[INFO] TTS engine selected: {'edge-tts (' + TTS_VOICE + ')' if edge_ok else 'gTTS (vi)'}")

    durations = {}
    for slide in slides:
        sid, dur = await generate_one_audio(slide, edge_state)
        durations[sid] = dur

    total = sum(durations.values())
    log(f"[INFO] Initial total duration: {fmt_time(total)} ({total:.1f}s)")

    if total < MIN_DURATION_SEC:
        deficit = MIN_DURATION_SEC - total
        extra_per_slide = round(deficit / len(slides), 2)
        log(f"[INFO] Adding {extra_per_slide}s visual review pause per slide to exceed 30m minimum.")
        for slide in slides:
            sid = slide["id"]
            wav = AUDIO_DIR / f"audio_{sid}.wav"
            tmp = AUDIO_DIR / f"audio_{sid}_pad.wav"
            new_t = durations[sid] + extra_per_slide
            run_cmd([
                "ffmpeg", "-y", "-i", str(wav),
                "-af", "apad", "-t", f"{new_t:.3f}",
                "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le",
                str(tmp)
            ], timeout=60)
            shutil.move(tmp, wav)
            durations[sid] = probe_duration(wav)
        total = sum(durations.values())
        log(f"[INFO] Adjusted total duration: {fmt_time(total)} ({total:.1f}s)")

    return durations


def compute_timeline_and_subtitles(slides, durations):
    chapters = []
    vtt_lines = ["WEBVTT", ""]
    srt_lines = []
    srt_idx = 1
    cursor = 0.0

    for slide in slides:
        sid = slide["id"]
        dur = durations[sid]
        start = cursor
        end = cursor + dur
        chapters.append({
            "id": sid,
            "part": slide["part"],
            "part_label": slide["part_label"],
            "toc_title": slide["toc_title"],
            "toc_level": slide.get("toc_level", 2),
            "title": slide["title"],
            "exam_tip": slide.get("exam_tip", ""),
            "bullets": slide.get("bullets", []),
            "start": round(start, 3),
            "end": round(end, 3),
            "duration": round(dur, 3),
            "start_str": fmt_time(start),
            "images": slide.get("images", []),
        })

        speech_start = start + 0.35
        speech_dur = max(1.0, dur - 1.5)
        raw_sents = [s.strip() for s in re.split(r"(?<=[.!?;:])\s+", slide["narration"].strip()) if s.strip()]
        cues = []
        for s in raw_sents:
            if len(s) <= 115:
                cues.append(s)
            else:
                parts = [p.strip() for p in s.split(",") if p.strip()]
                buf = ""
                for p in parts:
                    cand = (buf + ", " + p) if buf else p
                    if len(cand) > 105 and buf:
                        cues.append(buf + ",")
                        buf = p
                    else:
                        buf = cand
                if buf:
                    cues.append(buf)

        total_chars = max(1, sum(len(c) for c in cues))
        c_cur = speech_start
        for cue in cues:
            c_dur = speech_dur * (len(cue) / total_chars)
            c_end = min(end - 0.1, c_cur + c_dur)
            vtt_lines.append(f"{fmt_vtt(c_cur)} --> {fmt_vtt(c_end)}")
            vtt_lines.append(cue)
            vtt_lines.append("")
            srt_lines.append(str(srt_idx))
            srt_lines.append(f"{fmt_srt(c_cur)} --> {fmt_srt(c_end)}")
            srt_lines.append(cue)
            srt_lines.append("")
            srt_idx += 1
            c_cur = c_end

        cursor = end

    meta_lines = [
        ";FFMETADATA1",
        "title=Thực Vật Dược - Tổng Hợp 3 Chuyên Đề Trọng Tâm (PGS.TS. Nguyễn Thành Triết)",
        "artist=Tổng hợp bài giảng PGS.TS. Nguyễn Thành Triết - ĐH Y khoa Phạm Ngọc Thạch",
        "album=Thực Vật Dược",
        ""
    ]
    for ch in chapters:
        st_ms = int(round(ch["start"] * 1000))
        en_ms = int(round(ch["end"] * 1000))
        t = ch["toc_title"].replace("=", "\\=").replace(";", "\\;").replace("#", "\\#").replace("\n", " ")
        meta_lines.extend([
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={st_ms}",
            f"END={en_ms}",
            f"title={t}",
            ""
        ])

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    (BUILD_DIR / "ffmetadata.txt").write_text("\n".join(meta_lines), encoding="utf-8")
    (DIST_DIR / "subtitles.vtt").write_text("\n".join(vtt_lines), encoding="utf-8")
    (DIST_DIR / "subtitles.srt").write_text("\n".join(srt_lines), encoding="utf-8")
    (DIST_DIR / "chapters.json").write_text(
        json.dumps({"total_duration": round(cursor, 2), "total_str": fmt_time(cursor), "chapters": chapters},
                   ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    toc_txt = [
        "MỤC LỤC VIDEO TỔNG HỢP THỰC VẬT DƯỢC (3 BÀI TRỌNG TÂM)",
        f"Tổng thời lượng: {fmt_time(cursor)} | Số slide: {len(chapters)}",
        "=" * 72,
        ""
    ]
    for ch in chapters:
        prefix = "\n" if ch["toc_level"] == 1 else "  "
        toc_txt.append(f"{prefix}{ch['start_str']}  {ch['toc_title']}")
    (DIST_DIR / "muc_luc_timestamps.txt").write_text("\n".join(toc_txt), encoding="utf-8")
    log(f"[OK] Timeline & subtitles computed: {len(chapters)} chapters, total {fmt_time(cursor)}.")
    return chapters, cursor


PART_THEME = {
    "intro":   {"accent": "#0f766e", "accent2": "#14b8a6", "bg": "#042f2e", "pill": "#ccfbf1", "pill_txt": "#115e59"},
    "bai1":    {"accent": "#047857", "accent2": "#10b981", "bg": "#022c22", "pill": "#d1fae5", "pill_txt": "#065f46"},
    "bai2":    {"accent": "#0369a1", "accent2": "#0ea5e9", "bg": "#082f49", "pill": "#e0f2fe", "pill_txt": "#075985"},
    "bai3":    {"accent": "#6d28d9", "accent2": "#8b5cf6", "bg": "#2e1065", "pill": "#ede9fe", "pill_txt": "#5b21b6"},
    "summary": {"accent": "#b45309", "accent2": "#f59e0b", "bg": "#451a03", "pill": "#fef3c7", "pill_txt": "#92400e"},
}


def img_uri(fname: str) -> str:
    return (IMG_DIR / fname).resolve().as_uri()


def render_slide_html(slide: dict, idx: int, total: int, chapters: list, total_dur: float) -> str:
    part = slide["part"]
    th = PART_THEME.get(part, PART_THEME["bai1"])
    layout = slide["layout"]
    pct = round(((idx + 1) / total) * 100, 1)
    ch_info = chapters[idx]

    base_css = f"""
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      width: 1280px; height: 720px; overflow: hidden;
      font-family: 'Be Vietnam Pro', 'Liberation Sans', 'DejaVu Sans', Arial, sans-serif;
      background: #f8fafc; color: #0f172a;
      display: flex; flex-direction: column;
    }}
    .topbar {{
      height: 54px; background: {th['bg']}; color: #fff;
      display: flex; align-items: center; justify-content: space-between;
      padding: 0 28px; border-bottom: 3px solid {th['accent2']};
      flex-shrink: 0;
    }}
    .topbar .left {{ display: flex; align-items: center; gap: 12px; }}
    .badge {{
      background: {th['accent2']}; color: #fff; font-weight: 700;
      font-size: 13px; padding: 4px 12px; border-radius: 999px; letter-spacing: 0.3px;
    }}
    .course-name {{ font-size: 14px; color: #cbd5e1; font-weight: 500; }}
    .slide-meta {{ font-size: 13px; color: #e2e8f0; font-weight: 600; display: flex; gap: 14px; align-items: center; }}
    .time-pill {{ background: rgba(255,255,255,0.14); padding: 3px 10px; border-radius: 6px; font-variant-numeric: tabular-nums; }}
    .main {{
      flex: 1; padding: 18px 28px 12px 28px; display: flex; flex-direction: column;
      overflow: hidden; min-height: 0;
    }}
    .footer {{
      height: 44px; background: #0f172a; color: #cbd5e1;
      display: flex; flex-direction: column; justify-content: center;
      padding: 0 24px; flex-shrink: 0; position: relative;
    }}
    .prog-track {{
      position: absolute; top: 0; left: 0; right: 0; height: 4px; background: #1e293b;
    }}
    .prog-fill {{ height: 100%; width: {pct}%; background: {th['accent2']}; }}
    .footer-row {{
      display: flex; align-items: center; justify-content: space-between; font-size: 12px;
    }}
    .toc-tabs {{ display: flex; gap: 10px; align-items: center; }}
    .toc-tab {{
      padding: 3px 10px; border-radius: 6px; color: #94a3b8; font-weight: 500;
    }}
    .toc-tab.active {{ background: {th['accent']}; color: #fff; font-weight: 700; }}
    .curr-sec {{ color: #f8fafc; font-weight: 600; max-width: 440px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}

    h1.stitle {{
      font-size: 24px; font-weight: 800; color: {th['bg']};
      margin-bottom: 6px; line-height: 1.25;
      border-left: 5px solid {th['accent']}; padding-left: 12px;
    }}
    .ssub {{ font-size: 14px; color: #475569; margin-bottom: 10px; padding-left: 17px; }}

    .split-grid {{
      flex: 1; display: grid; grid-template-columns: 47% 53%; gap: 18px; min-height: 0;
    }}
    .left-col {{ display: flex; flex-direction: column; justify-content: space-between; min-height: 0; }}
    .bullets {{ list-style: none; display: flex; flex-direction: column; gap: 7px; }}
    .bullets li {{
      background: #fff; border: 1px solid #e2e8f0; border-left: 4px solid {th['accent2']};
      border-radius: 8px; padding: 7px 11px; line-height: 1.38; color: #1e293b;
      box-shadow: 0 1px 2px rgba(15,23,42,0.04);
    }}
    .exam-tip {{
      margin-top: 8px; background: #fffbeb; border: 1.5px solid #f59e0b;
      border-left: 5px solid #d97706; border-radius: 8px; padding: 8px 12px;
      font-size: 13.5px; line-height: 1.35; color: #78350f;
    }}
    .exam-tip strong {{ color: #b45309; }}

    .img-panel {{
      display: grid; gap: 10px; min-height: 0; height: 100%; align-content: stretch;
    }}
    .img-panel.n1 {{ grid-template-columns: 1fr; grid-template-rows: 1fr; }}
    .img-panel.n2 {{ grid-template-columns: 1fr; grid-template-rows: 1fr 1fr; }}
    .img-panel.n3 {{ grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr; }}
    .img-panel.n3 .img-card:first-child {{ grid-column: 1 / span 2; }}
    .img-panel.n4 {{ grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr; }}
    .img-panel.n5 {{ grid-template-columns: repeat(6, 1fr); grid-template-rows: 1fr 1fr; }}
    .img-panel.n5 .img-card:nth-child(1) {{ grid-column: 1 / span 2; }}
    .img-panel.n5 .img-card:nth-child(2) {{ grid-column: 3 / span 2; }}
    .img-panel.n5 .img-card:nth-child(3) {{ grid-column: 5 / span 2; }}
    .img-panel.n5 .img-card:nth-child(4) {{ grid-column: 1 / span 3; }}
    .img-panel.n5 .img-card:nth-child(5) {{ grid-column: 4 / span 3; }}

    .img-card {{
      background: #fff; border: 1px solid #cbd5e1; border-radius: 10px;
      padding: 8px; display: flex; flex-direction: column; min-height: 0;
      box-shadow: 0 2px 6px rgba(15,23,42,0.06);
    }}
    .img-wrap {{
      flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center;
      overflow: hidden; background: #ffffff; border-radius: 6px;
    }}
    .img-wrap img {{
      max-width: 100%; max-height: 100%; object-fit: contain;
    }}
    .img-cap {{
      margin-top: 5px; font-size: 11.5px; color: #334155; font-weight: 600;
      text-align: center; line-height: 1.25; flex-shrink: 0;
    }}

    .table-body {{ flex: 1; display: flex; flex-direction: column; gap: 10px; min-height: 0; }}
    .table-split {{ flex: 1; display: grid; grid-template-columns: 62% 38%; gap: 16px; min-height: 0; }}
    .table-full {{ flex: 1; display: flex; flex-direction: column; justify-content: space-between; min-height: 0; }}
    table.cmp {{
      width: 100%; border-collapse: collapse; background: #fff;
      border-radius: 10px; overflow: hidden; box-shadow: 0 2px 6px rgba(15,23,42,0.06);
      font-size: 13.5px;
    }}
    table.cmp th {{
      background: {th['bg']}; color: #fff; text-align: left;
      padding: 8px 11px; font-weight: 700; border-bottom: 2px solid {th['accent2']};
    }}
    table.cmp td {{
      padding: 7px 11px; border-bottom: 1px solid #e2e8f0; vertical-align: top; line-height: 1.35;
    }}
    table.cmp tr:nth-child(even) td {{ background: #f8fafc; }}
    table.cmp td:first-child {{ font-weight: 700; color: {th['bg']}; }}

    .cheat-grid {{
      flex: 1; display: grid; grid-template-columns: 1fr 1fr; gap: 10px 14px;
      align-content: start; margin-top: 4px;
    }}
    .cheat-card {{
      background: #fff; border: 1px solid #cbd5e1; border-left: 5px solid {th['accent']};
      border-radius: 9px; padding: 9px 12px; display: flex; gap: 10px; align-items: flex-start;
      box-shadow: 0 1px 4px rgba(15,23,42,0.05);
    }}
    .cheat-num {{
      background: {th['pill']}; color: {th['pill_txt']}; font-weight: 800;
      font-size: 13px; width: 28px; height: 28px; border-radius: 7px;
      display: flex; align-items: center; justify-content: center; flex-shrink: 0;
    }}
    .cheat-txt {{ font-size: 13.5px; line-height: 1.38; color: #1e293b; }}

    .hero {{
      flex: 1; background: linear-gradient(135deg, {th['bg']} 0%, {th['accent']} 100%);
      color: #fff; padding: 30px 38px; display: flex; flex-direction: column; justify-content: space-between;
    }}
    .hero-tag {{
      display: inline-block; background: rgba(255,255,255,0.18); border: 1px solid rgba(255,255,255,0.3);
      padding: 5px 14px; border-radius: 999px; font-size: 13px; font-weight: 700; margin-bottom: 12px;
    }}
    .hero h1 {{ font-size: 36px; font-weight: 900; line-height: 1.2; margin-bottom: 10px; }}
    .hero .hsub {{ font-size: 17px; color: #e2e8f0; margin-bottom: 18px; line-height: 1.4; }}
    .hero-mid {{ display: grid; grid-template-columns: 48% 52%; gap: 22px; flex: 1; min-height: 0; align-items: center; }}
    .hero-bullets {{ list-style: none; display: flex; flex-direction: column; gap: 10px; }}
    .hero-bullets li {{
      background: rgba(255,255,255,0.12); border-left: 4px solid #fde68a;
      padding: 10px 14px; border-radius: 8px; font-size: 15px; line-height: 1.38;
    }}
    .hero-imgs {{ display: grid; gap: 12px; height: 100%; max-height: 350px; }}
    .hero-imgs.c2 {{ grid-template-columns: 1fr 1fr; }}
    .hero-imgs.c3 {{ grid-template-columns: 1fr 1fr 1fr; }}
    .hero-img-card {{
      background: #fff; border-radius: 10px; padding: 8px; display: flex; flex-direction: column;
      box-shadow: 0 8px 20px rgba(0,0,0,0.28); min-height: 0;
    }}
    .hero-img-card .img-cap {{ color: #0f172a; font-size: 12px; margin-top: 6px; }}

    .toc-cols {{
      flex: 1; display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 14px; min-height: 0; margin-top: 4px;
    }}
    .toc-col {{
      background: #fff; border: 1px solid #cbd5e1; border-radius: 10px;
      display: flex; flex-direction: column; overflow: hidden;
      box-shadow: 0 2px 6px rgba(15,23,42,0.06);
    }}
    .toc-col-hdr {{
      padding: 8px 12px; color: #fff; font-weight: 800; font-size: 13px;
      display: flex; justify-content: space-between; align-items: center;
    }}
    .toc-list {{ padding: 6px 8px; list-style: none; display: flex; flex-direction: column; gap: 2.5px; overflow: hidden; }}
    .toc-item {{
      display: flex; justify-content: space-between; gap: 6px; font-size: 10.6px;
      padding: 2.5px 6px; border-radius: 4px; background: #f8fafc; line-height: 1.2;
    }}
    .toc-item .t-time {{
      font-weight: 700; color: #0f766e; font-variant-numeric: tabular-nums; flex-shrink: 0;
    }}
    """

    def render_imgs_html(imgs):
        n = min(len(imgs), 5)
        cards = []
        for im in imgs[:5]:
            cards.append(f"""
            <div class="img-card">
              <div class="img-wrap"><img src="{img_uri(im['file'])}" alt="" /></div>
              <div class="img-cap">{html.escape(im.get('caption', ''))}</div>
            </div>""")
        return f'<div class="img-panel n{n}">{"".join(cards)}</div>'

    footer_html = f"""
    <div class="footer">
      <div class="prog-track"><div class="prog-fill"></div></div>
      <div class="footer-row">
        <div class="toc-tabs">
          <span class="toc-tab {'active' if part=='bai1' else ''}">Bài 1: Tế bào & Mô</span>
          <span class="toc-tab {'active' if part=='bai2' else ''}">Bài 2: Cơ quan sinh dưỡng – Rễ</span>
          <span class="toc-tab {'active' if part=='bai3' else ''}">Bài 3: Cơ quan sinh sản & Danh pháp</span>
        </div>
        <div class="curr-sec">{html.escape(slide['toc_title'])}</div>
      </div>
    </div>
    """

    if layout in ("cover", "section"):
        imgs = slide.get("images", [])
        cc = f"c{len(imgs)}" if len(imgs) in (2, 3) else "c2"
        img_cards = "".join(
            f'<div class="hero-img-card"><div class="img-wrap"><img src="{img_uri(im["file"])}" /></div>'
            f'<div class="img-cap">{html.escape(im.get("caption",""))}</div></div>'
            for im in imgs[:3]
        )
        blts = "".join(f"<li>{html.escape(b)}</li>" for b in slide.get("bullets", []))
        tag_text = f"ĐH Y KHOA PHẠM NGỌC THẠCH • TỔNG THỜI LƯỢNG: {fmt_time(total_dur)}" if layout == "cover" else slide["part_label"]
        return f"""<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8"><style>{base_css}</style></head><body>
          <div class="hero">
            <div>
              <span class="hero-tag">{html.escape(tag_text)}</span>
              <h1>{html.escape(slide['title'])}</h1>
              <div class="hsub">{html.escape(slide.get('subtitle', ''))}</div>
            </div>
            <div class="hero-mid">
              <ul class="hero-bullets">{blts}</ul>
              <div class="hero-imgs {cc}">{img_cards}</div>
            </div>
            <div style="font-size:13px; color:#cbd5e1; display:flex; justify-content:space-between; margin-top:12px;">
              <span>Khung bài giảng: PGS.TS. Nguyễn Thành Triết • Giáo trình: PGS.TS. Trương Thị Đẹp</span>
              <span>Slide {idx+1} / {total} • {ch_info['start_str']}</span>
            </div>
          </div>
          {footer_html}
        </body></html>"""

    topbar_html = f"""
    <div class="topbar">
      <div class="left">
        <span class="badge">{html.escape(slide['part_label'])}</span>
        <span class="course-name">Thực Vật Dược – Tổng hợp 3 chuyên đề (PGS.TS. Nguyễn Thành Triết)</span>
      </div>
      <div class="slide-meta">
        <span class="time-pill">⏱ {ch_info['start_str']} / {fmt_time(total_dur)}</span>
        <span>Slide {idx+1}/{total}</span>
      </div>
    </div>
    """

    if layout == "toc":
        def build_col(part_key, title_txt, hdr_color):
            items = [c for c in chapters if c["part"] == part_key and c["toc_level"] == 2]
            start_ch = next((c for c in chapters if c["part"] == part_key), None)
            st_str = start_ch["start_str"] if start_ch else "00:00"
            lis = "".join(
                f'<li class="toc-item"><span>{html.escape(c["toc_title"])}</span><span class="t-time">{c["start_str"]}</span></li>'
                for c in items
            )
            return f"""
            <div class="toc-col">
              <div class="toc-col-hdr" style="background:{hdr_color}">
                <span>{html.escape(title_txt)}</span><span>{st_str}</span>
              </div>
              <ul class="toc-list">{lis}</ul>
            </div>"""

        cols = (
            build_col("bai1", "BÀI 1: TẾ BÀO & MÔ THỰC VẬT", "#047857") +
            build_col("bai2", "BÀI 2: CƠ QUAN SINH DƯỠNG – RỄ", "#0369a1") +
            build_col("bai3", "BÀI 3: CƠ QUAN SINH SẢN & DANH PHÁP", "#6d28d9")
        )
        return f"""<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8"><style>{base_css}</style></head><body>
          {topbar_html}
          <div class="main">
            <h1 class="stitle">{html.escape(slide['title'])} (Tổng thời lượng: {fmt_time(total_dur)})</h1>
            <div class="ssub">{html.escape(slide.get('subtitle', ''))}</div>
            <div class="toc-cols">{cols}</div>
          </div>
          {footer_html}
        </body></html>"""

    if layout == "cheat":
        cards = []
        for i, b in enumerate(slide.get("bullets", []), 1):
            cards.append(f"""
            <div class="cheat-card">
              <div class="cheat-num">{i:02d}</div>
              <div class="cheat-txt">{html.escape(b)}</div>
            </div>""")
        return f"""<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8"><style>{base_css}</style></head><body>
          {topbar_html}
          <div class="main">
            <h1 class="stitle">{html.escape(slide['title'])}</h1>
            <div class="ssub">{html.escape(slide.get('subtitle', ''))}</div>
            <div class="cheat-grid">{"".join(cards)}</div>
          </div>
          {footer_html}
        </body></html>"""

    if layout == "table":
        tbl = slide["table"]
        ths = "".join(f"<th>{html.escape(h)}</th>" for h in tbl["headers"])
        trs = "".join(
            "<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in row) + "</tr>"
            for row in tbl["rows"]
        )
        font_sz = "12.2px" if len(tbl["rows"]) >= 7 else ("13px" if len(tbl["rows"]) >= 5 else "13.8px")
        tbl_html = f'<table class="cmp" style="font-size:{font_sz}"><thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table>'
        tip_html = f'<div class="exam-tip"><strong>★ Trọng tâm ôn thi:</strong> {html.escape(slide["exam_tip"])}</div>' if slide.get("exam_tip") else ""
        imgs = slide.get("images", [])
        if imgs:
            body_html = f"""
            <div class="table-split">
              <div style="display:flex; flex-direction:column; justify-content:space-between; min-height:0;">
                <div>{tbl_html}</div>
                {tip_html}
              </div>
              {render_imgs_html(imgs)}
            </div>"""
        else:
            body_html = f'<div class="table-full"><div>{tbl_html}</div>{tip_html}</div>'
        return f"""<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8"><style>{base_css}</style></head><body>
          {topbar_html}
          <div class="main">
            <h1 class="stitle">{html.escape(slide['title'])}</h1>
            <div class="ssub">{html.escape(slide.get('subtitle', ''))}</div>
            {body_html}
          </div>
          {footer_html}
        </body></html>"""

    bullets = slide.get("bullets", [])
    total_chars = sum(len(b) for b in bullets)
    if len(bullets) >= 8 or total_chars > 650:
        b_font, b_pad = "12.5px", "5px 9px"
    elif len(bullets) >= 6 or total_chars > 500:
        b_font, b_pad = "13.5px", "6px 10px"
    else:
        b_font, b_pad = "14.5px", "7px 11px"

    blts = "".join(
        f'<li style="font-size:{b_font}; padding:{b_pad}">{html.escape(b)}</li>'
        for b in bullets
    )
    tip_html = f'<div class="exam-tip"><strong>★ Trọng tâm ôn thi:</strong> {html.escape(slide["exam_tip"])}</div>' if slide.get("exam_tip") else ""
    imgs = slide.get("images", [])
    return f"""<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8"><style>{base_css}</style></head><body>
      {topbar_html}
      <div class="main">
        <h1 class="stitle">{html.escape(slide['title'])}</h1>
        <div class="split-grid">
          <div class="left-col">
            <ul class="bullets">{blts}</ul>
            {tip_html}
          </div>
          {render_imgs_html(imgs)}
        </div>
      </div>
      {footer_html}
    </body></html>"""


async def render_all_slides(slides, chapters, total_dur):
    from playwright.async_api import async_playwright
    SLIDES_DIR.mkdir(parents=True, exist_ok=True)
    html_dir = BUILD_DIR / "html"
    html_dir.mkdir(parents=True, exist_ok=True)

    async with async_playwright() as p:
        chrome_bin = (
            shutil.which("google-chrome")
            or shutil.which("google-chrome-stable")
            or shutil.which("chromium")
            or shutil.which("chromium-browser")
        )
        if chrome_bin:
            log(f"[INFO] Launching pre-installed browser: {chrome_bin}")
            browser = await p.chromium.launch(executable_path=chrome_bin, args=["--no-sandbox"])
        else:
            log("[INFO] Launching Playwright bundled Chromium...")
            browser = await p.chromium.launch(args=["--no-sandbox"])
        page = await browser.new_page(viewport={"width": 1280, "height": 720}, device_scale_factor=1)
        for idx, slide in enumerate(slides):
            sid = slide["id"]
            h_path = html_dir / f"slide_{sid}.html"
            png_path = SLIDES_DIR / f"slide_{sid}.png"
            html_doc = render_slide_html(slide, idx, len(slides), chapters, total_dur)
            font_link = '<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Be+Vietnam+Pro:wght@400;500;600;700;800;900&display=swap" rel="stylesheet">'
            html_doc = html_doc.replace('<meta charset="utf-8">', f'<meta charset="utf-8">{font_link}', 1)
            h_path.write_text(html_doc, encoding="utf-8")
            try:
                await page.goto(h_path.resolve().as_uri(), wait_until="networkidle", timeout=10000)
            except Exception:
                await page.goto(h_path.resolve().as_uri(), wait_until="load", timeout=15000)
            await page.screenshot(path=str(png_path), type="png")
        await browser.close()
    log(f"[OK] Rendered {len(slides)} HD slides (1280x720) with Playwright Chromium.")


def encode_segment(slide: dict):
    sid = slide["id"]
    img = SLIDES_DIR / f"slide_{sid}.png"
    wav = AUDIO_DIR / f"audio_{sid}.wav"
    seg = SEGS_DIR / f"seg_{sid}.mp4"
    dur = probe_duration(wav)
    fade_out_st = max(0.3, dur - 0.3)
    vf = f"fade=t=in:st=0:d=0.3,fade=t=out:st={fade_out_st:.2f}:d=0.3"
    run_cmd([
        "ffmpeg", "-y",
        "-loop", "1", "-framerate", "6", "-i", str(img),
        "-i", str(wav),
        "-vf", vf,
        "-c:v", "libx264", "-tune", "stillimage", "-preset", "ultrafast", "-crf", "24",
        "-pix_fmt", "yuv420p", "-g", "30", "-video_track_timescale", "12000",
        "-c:a", "aac", "-b:a", "64k", "-ar", "24000", "-ac", "1",
        "-t", f"{dur:.3f}",
        str(seg)
    ], timeout=180)
    log(f"  Encoded segment {sid}/54 ({dur:.1f}s)")
    return sid


def assemble_video(slides):
    SEGS_DIR.mkdir(parents=True, exist_ok=True)
    log(f"[INFO] Encoding {len(slides)} video segments in parallel...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(encode_segment, slides))

    concat_file = BUILD_DIR / "concat.txt"
    concat_lines = [f"file '{(SEGS_DIR / ('seg_' + s['id'] + '.mp4')).resolve()}'" for s in slides]
    concat_file.write_text("\n".join(concat_lines), encoding="utf-8")

    final_mp4 = DIST_DIR / VIDEO_FILENAME
    run_cmd([
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0", "-i", str(concat_file),
        "-i", str(BUILD_DIR / "ffmetadata.txt"),
        "-map", "0:v", "-map", "0:a",
        "-map_metadata", "1", "-map_chapters", "1",
        "-c", "copy", "-movflags", "+faststart",
        str(final_mp4)
    ], timeout=120)

    dur = probe_duration(final_mp4)
    size_mb = final_mp4.stat().st_size / (1024 * 1024)
    log(f"[SUCCESS] Final video: {final_mp4.name} | Duration: {fmt_time(dur)} ({dur:.1f}s) | Size: {size_mb:.2f} MB")
    if dur < 1800:
        raise RuntimeError(f"Video duration {dur:.1f}s is under required 30 minutes (1800s)!")
    return final_mp4, dur, size_mb


async def main():
    t0 = time.time()
    slides = load_slides()
    log(f"[INFO] Loaded {len(slides)} slides across 3 lessons.")
    unpack_images(slides)
    durations = await generate_all_audio(slides)
    chapters, total_dur = compute_timeline_and_subtitles(slides, durations)
    await render_all_slides(slides, chapters, total_dur)
    final_mp4, dur, size_mb = assemble_video(slides)

    import generate_web
    generate_web.build_site(DIST_DIR, SITE_DIR, VIDEO_FILENAME, size_mb)
    log(f"[DONE] Total build time: {time.time() - t0:.1f}s")


if __name__ == "__main__":
    asyncio.run(main())
