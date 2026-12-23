#!/usr/bin/env python3
"""Generate interactive GitHub Pages lecture video player with clickable Table of Contents."""

import json
import shutil
from pathlib import Path


def build_site(dist_dir: Path, site_dir: Path, video_filename: str, size_mb: float):
    site_dir.mkdir(parents=True, exist_ok=True)
    for fname in (video_filename, "subtitles.vtt", "subtitles.srt", "chapters.json", "muc_luc_timestamps.txt"):
        src = dist_dir / fname
        if src.exists():
            shutil.copy2(src, site_dir / fname)

    meta = json.loads((dist_dir / "chapters.json").read_text(encoding="utf-8"))
    total_str = meta["total_str"]
    chapters_json = json.dumps(meta["chapters"], ensure_ascii=False)

    # Copy first slide as poster
    poster_src = dist_dir.parent / "build" / "slides" / "slide_01.png"
    if poster_src.exists():
        shutil.copy2(poster_src, site_dir / "poster.png")

    html_content = f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Thực Vật Dược – Video Tổng Hợp 3 Chuyên Đề ({total_str})</title>
  <style>
    :root {{
      --bg: #0b1120; --panel: #111827; --card: #1e293b; --border: #334155;
      --text: #f1f5f9; --muted: #94a3b8; --accent: #10b981; --accent2: #0ea5e9; --amber: #f59e0b;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif;
      background: var(--bg); color: var(--text); min-height: 100vh;
    }}
    header {{
      background: linear-gradient(90deg, #064e3b, #0c4a6e);
      padding: 14px 24px; border-bottom: 2px solid var(--accent);
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
    }}
    header h1 {{ font-size: 1.15rem; font-weight: 800; }}
    header p {{ font-size: 0.85rem; color: #cbd5e1; margin-top: 2px; }}
    .hdr-actions {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    .btn {{
      background: rgba(255,255,255,0.14); color: #fff; border: 1px solid rgba(255,255,255,0.25);
      padding: 7px 13px; border-radius: 8px; text-decoration: none; font-size: 0.83rem; font-weight: 600;
      cursor: pointer; transition: 0.15s;
    }}
    .btn:hover {{ background: rgba(255,255,255,0.24); }}
    .btn.primary {{ background: var(--accent); border-color: var(--accent); color: #022c22; }}
    .btn.primary:hover {{ filter: brightness(1.08); }}

    .container {{
      max-width: 1480px; margin: 0 auto; padding: 18px 20px;
      display: grid; grid-template-columns: 1fr 410px; gap: 18px; align-items: start;
    }}
    @media (max-width: 1040px) {{
      .container {{ grid-template-columns: 1fr; }}
    }}
    .player-card {{
      background: var(--panel); border: 1px solid var(--border); border-radius: 14px; overflow: hidden;
    }}
    video {{
      width: 100%; aspect-ratio: 16 / 9; background: #000; display: block;
    }}
    .controls-bar {{
      padding: 12px 16px; border-top: 1px solid var(--border);
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px;
    }}
    .ctrl-group {{ display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }}
    .speed-btn {{
      background: var(--card); color: var(--muted); border: 1px solid var(--border);
      padding: 5px 10px; border-radius: 6px; font-size: 0.8rem; font-weight: 600; cursor: pointer;
    }}
    .speed-btn.active, .speed-btn:hover {{ background: var(--accent); color: #022c22; border-color: var(--accent); }}

    .now-playing {{
      margin-top: 14px; background: var(--panel); border: 1px solid var(--border);
      border-radius: 14px; padding: 16px 18px;
    }}
    .np-badge {{
      display: inline-block; font-size: 0.75rem; font-weight: 700; padding: 3px 10px;
      border-radius: 999px; background: rgba(16,185,129,0.2); color: #6ee7b7; margin-bottom: 6px;
    }}
    .np-title {{ font-size: 1.05rem; font-weight: 700; margin-bottom: 8px; }}
    .np-tip {{
      background: rgba(245,158,11,0.12); border-left: 4px solid var(--amber);
      padding: 10px 12px; border-radius: 8px; font-size: 0.88rem; color: #fde68a; line-height: 1.45;
      margin-bottom: 10px;
    }}
    .np-bullets {{ padding-left: 18px; font-size: 0.88rem; color: #cbd5e1; line-height: 1.5; }}
    .np-bullets li {{ margin-bottom: 4px; }}

    .toc-panel {{
      background: var(--panel); border: 1px solid var(--border); border-radius: 14px;
      display: flex; flex-direction: column; max-height: calc(100vh - 105px); position: sticky; top: 14px;
    }}
    .toc-header {{ padding: 14px 16px 10px; border-bottom: 1px solid var(--border); }}
    .toc-header h2 {{ font-size: 0.98rem; margin-bottom: 8px; display: flex; justify-content: space-between; }}
    .search-box {{
      width: 100%; padding: 8px 11px; border-radius: 8px; border: 1px solid var(--border);
      background: var(--bg); color: var(--text); font-size: 0.85rem; margin-bottom: 8px;
    }}
    .filter-tabs {{ display: flex; gap: 5px; flex-wrap: wrap; }}
    .ftab {{
      background: var(--card); color: var(--muted); border: 1px solid var(--border);
      padding: 4px 9px; border-radius: 6px; font-size: 0.76rem; font-weight: 600; cursor: pointer;
    }}
    .ftab.active {{ background: var(--accent2); color: #082f49; border-color: var(--accent2); }}
    .toc-list {{ overflow-y: auto; padding: 8px; flex: 1; }}
    .ch-item {{
      display: flex; align-items: flex-start; gap: 10px; padding: 8px 10px; border-radius: 8px;
      cursor: pointer; transition: 0.12s; margin-bottom: 3px; border: 1px solid transparent;
    }}
    .ch-item:hover {{ background: var(--card); }}
    .ch-item.level1 {{ background: rgba(16,185,129,0.1); font-weight: 700; margin-top: 6px; }}
    .ch-item.active {{ background: rgba(14,165,233,0.2); border-color: var(--accent2); }}
    .ch-time {{
      font-size: 0.78rem; font-weight: 700; color: #34d399; font-variant-numeric: tabular-nums;
      background: rgba(16,185,129,0.14); padding: 2px 6px; border-radius: 5px; flex-shrink: 0;
    }}
    .ch-title {{ font-size: 0.83rem; line-height: 1.35; }}
  </style>
</head>
<body>
  <header>
    <div>
      <h1>🌿 Thực Vật Dược – Video Tổng Hợp 3 Chuyên Đề Trọng Tâm</h1>
      <p>PGS.TS. Nguyễn Thành Triết (ĐH Y khoa Phạm Ngọc Thạch) • Thời lượng: {total_str} • {len(meta['chapters'])} slide minh họa gốc</p>
    </div>
    <div class="hdr-actions">
      <a class="btn primary" href="{video_filename}" download>⬇ Tải Video MP4 ({size_mb:.1f} MB)</a>
      <a class="btn" href="muc_luc_timestamps.txt" target="_blank">📑 Tải Mục Lục</a>
      <a class="btn" href="subtitles.srt" download>💬 Phụ đề SRT</a>
    </div>
  </header>

  <main class="container">
    <section>
      <div class="player-card">
        <video id="vid" controls playsinline preload="metadata" poster="poster.png">
          <source src="{video_filename}" type="video/mp4" />
          <track label="Tiếng Việt" kind="subtitles" srclang="vi" src="subtitles.vtt" default />
          Trình duyệt của bạn không hỗ trợ phát video HTML5.
        </video>
        <div class="controls-bar">
          <div class="ctrl-group">
            <button class="speed-btn" onclick="prevChapter()">⏮ Slide trước</button>
            <button class="speed-btn" onclick="seekRel(-10)">↺ -10s</button>
            <button class="speed-btn" onclick="seekRel(10)">↻ +10s</button>
            <button class="speed-btn" onclick="nextChapter()">Slide sau ⏭</button>
          </div>
          <div class="ctrl-group">
            <span style="font-size:0.78rem;color:var(--muted)">Tốc độ:</span>
            <button class="speed-btn" data-rate="0.75" onclick="setRate(0.75,this)">0.75x</button>
            <button class="speed-btn active" data-rate="1" onclick="setRate(1,this)">1x</button>
            <button class="speed-btn" data-rate="1.25" onclick="setRate(1.25,this)">1.25x</button>
            <button class="speed-btn" data-rate="1.5" onclick="setRate(1.5,this)">1.5x</button>
            <button class="speed-btn" data-rate="2" onclick="setRate(2,this)">2x</button>
          </div>
        </div>
      </div>

      <div class="now-playing" id="nowPlaying">
        <span class="np-badge" id="npBadge">ĐANG PHÁT</span>
        <div class="np-title" id="npTitle">Chọn một mục trong Mục lục hoặc nhấn Play để bắt đầu học</div>
        <div class="np-tip" id="npTip" style="display:none"></div>
        <ul class="np-bullets" id="npBullets"></ul>
      </div>
    </section>

    <aside class="toc-panel">
      <div class="toc-header">
        <h2><span>📑 Mục Lục Video</span><span style="color:var(--muted);font-size:0.8rem">{total_str}</span></h2>
        <input class="search-box" id="searchInput" type="text" placeholder="Tìm nhanh (VD: Caspary, đính noãn, Velamen...)" oninput="renderToc()" />
        <div class="filter-tabs">
          <button class="ftab active" onclick="setFilter('all',this)">Tất cả</button>
          <button class="ftab" onclick="setFilter('bai1',this)">Bài 1: Tế bào–Mô</button>
          <button class="ftab" onclick="setFilter('bai2',this)">Bài 2: Rễ</button>
          <button class="ftab" onclick="setFilter('bai3',this)">Bài 3: Sinh sản</button>
        </div>
      </div>
      <div class="toc-list" id="tocList"></div>
    </aside>
  </main>

  <script>
    const CHAPTERS = {chapters_json};
    const vid = document.getElementById('vid');
    let activeIdx = 0;
    let currentFilter = 'all';

    function setFilter(f, btn) {{
      currentFilter = f;
      document.querySelectorAll('.ftab').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      renderToc();
    }}

    function setRate(r, btn) {{
      vid.playbackRate = r;
      document.querySelectorAll('[data-rate]').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
    }}

    function seekRel(sec) {{
      vid.currentTime = Math.max(0, Math.min(vid.duration || 99999, vid.currentTime + sec));
    }}

    function jumpTo(idx) {{
      const ch = CHAPTERS[idx];
      if (!ch) return;
      vid.currentTime = ch.start + 0.05;
      vid.play();
      updateActive(idx);
    }}

    function prevChapter() {{ jumpTo(Math.max(0, activeIdx - 1)); }}
    function nextChapter() {{ jumpTo(Math.min(CHAPTERS.length - 1, activeIdx + 1)); }}

    function renderToc() {{
      const q = (document.getElementById('searchInput').value || '').toLowerCase().trim();
      const box = document.getElementById('tocList');
      box.innerHTML = '';
      CHAPTERS.forEach((ch, idx) => {{
        if (currentFilter !== 'all' && ch.part !== currentFilter) return;
        const hay = (ch.toc_title + ' ' + ch.title + ' ' + (ch.exam_tip || '') + ' ' + (ch.bullets || []).join(' ')).toLowerCase();
        if (q && !hay.includes(q)) return;
        const el = document.createElement('div');
        el.className = 'ch-item' + (ch.toc_level === 1 ? ' level1' : '') + (idx === activeIdx ? ' active' : '');
        el.dataset.idx = idx;
        el.onclick = () => jumpTo(idx);
        el.innerHTML = `<span class="ch-time">${{ch.start_str}}</span><span class="ch-title">${{ch.toc_title}}</span>`;
        box.appendChild(el);
      }});
    }}

    function updateActive(idx) {{
      activeIdx = idx;
      const ch = CHAPTERS[idx];
      if (!ch) return;
      document.getElementById('npBadge').textContent = `${{ch.part_label}} • Slide ${{ch.id}} / ${{CHAPTERS.length}} • ${{ch.start_str}}`;
      document.getElementById('npTitle').textContent = ch.title;
      const tipEl = document.getElementById('npTip');
      if (ch.exam_tip) {{
        tipEl.style.display = 'block';
        tipEl.innerHTML = `<strong>★ Trọng tâm ôn thi:</strong> ${{ch.exam_tip}}`;
      }} else {{
        tipEl.style.display = 'none';
      }}
      const bl = document.getElementById('npBullets');
      bl.innerHTML = (ch.bullets || []).map(b => `<li>${{b}}</li>`).join('');

      document.querySelectorAll('.ch-item').forEach(el => {{
        el.classList.toggle('active', Number(el.dataset.idx) === idx);
      }});
      const act = document.querySelector('.ch-item.active');
      if (act) act.scrollIntoView({{ block: 'nearest', behavior: 'smooth' }});
    }}

    vid.addEventListener('timeupdate', () => {{
      const t = vid.currentTime;
      for (let i = CHAPTERS.length - 1; i >= 0; i--) {{
        if (t >= CHAPTERS[i].start) {{
          if (i !== activeIdx) updateActive(i);
          break;
        }}
      }}
    }});

    renderToc();
    updateActive(0);
  </script>
</body>
</html>
"""
    (site_dir / "index.html").write_text(html_content, encoding="utf-8")

    # Generate clean release notes markdown
    toc_raw = (dist_dir / "muc_luc_timestamps.txt").read_text(encoding="utf-8")
    rel_notes = (
        "# Video Tổng Hợp Thực Vật Dược – 3 Chuyên Đề Trọng Tâm\n\n"
        f"- **Tổng thời lượng:** `{total_str}` | **Dung lượng MP4:** `{size_mb:.1f} MB` | **Số slide minh họa gốc:** `{len(meta['chapters'])}`\n"
        "- **Nguồn bài giảng & hình ảnh gốc:** PGS.TS. Nguyễn Thành Triết (ĐH Y khoa Phạm Ngọc Thạch)\n"
        "- **Bổ sung chuẩn hóa:** Giáo trình *Thực vật dược* (PGS.TS. Trương Thị Đẹp)\n"
        "- **Xem trực tuyến có Mục lục bấm nhảy (GitHub Pages):** https://viet6996z123-glitch.github.io/thuc-vat-duoc-video/\n\n"
        "## Mục lục chi tiết (Timestamps)\n"
        "```text\n"
        f"{toc_raw}\n"
        "```\n"
    )
    (dist_dir / "release_notes.md").write_text(rel_notes, encoding="utf-8")
    print(f"[OK] Built interactive GitHub Pages player at {site_dir / 'index.html'}")
