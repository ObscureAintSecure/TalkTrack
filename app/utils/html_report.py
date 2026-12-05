"""Generate a self-contained HTML report from a recording directory."""

import json
from html import escape
from pathlib import Path

SPEAKER_COLORS = [
    "#89b4fa",  # blue
    "#a6e3a1",  # green
    "#fab387",  # peach
    "#f5c2e7",  # pink
    "#94e2d5",  # teal
    "#f9e2af",  # yellow
    "#cba6f7",  # mauve
    "#f38ba8",  # red
]


def _format_duration(seconds):
    s = int(seconds)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _format_timestamp(seconds):
    s = int(seconds)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _read_text(path):
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def generate_report(rec_dir):
    rec_dir = Path(rec_dir)
    metadata = _read_json(rec_dir / "metadata.json") or {}
    transcript_data = _read_json(rec_dir / "transcript.json")
    speaker_names = _read_json(rec_dir / "speaker_names.json") or {}
    summary = _read_text(rec_dir / "summary.md")
    action_items = _read_json(rec_dir / "action_items.json")
    notes = _read_text(rec_dir / "notes.txt")

    name = escape(metadata.get("name", "") or rec_dir.name)
    started = metadata.get("started_at", "")
    duration = metadata.get("duration", 0)

    if started:
        from datetime import datetime
        try:
            dt = datetime.fromisoformat(started)
            date_str = dt.strftime("%B %d, %Y at %I:%M %p")
        except ValueError:
            date_str = escape(started)
    else:
        date_str = ""

    speakers = []
    if transcript_data and transcript_data.get("segments"):
        seen = set()
        for seg in transcript_data["segments"]:
            sp = seg.get("speaker", "")
            if sp and sp not in seen:
                seen.add(sp)
                speakers.append(sp)
    color_map = {sp: SPEAKER_COLORS[i % len(SPEAKER_COLORS)] for i, sp in enumerate(speakers)}

    sections = []

    if summary:
        sections.append(_section("Summary", f"<p>{escape(summary)}</p>"))

    if action_items:
        items_html = []
        for item in action_items:
            task = escape(item.get("task", ""))
            assignee = escape(item.get("assignee", ""))
            completed = item.get("completed", False)
            style = ' style="text-decoration: line-through; opacity: 0.6;"' if completed else ""
            check = "&#9745;" if completed else "&#9744;"
            assignee_span = f' <span style="color: #a6adc8;">({assignee})</span>' if assignee else ""
            items_html.append(f'<div class="action-item"{style}>{check} {task}{assignee_span}</div>')
        sections.append(_section("Action Items", "\n".join(items_html)))

    if notes:
        notes_html = escape(notes).replace("\n", "<br>")
        sections.append(_section("Notes", f'<div class="notes">{notes_html}</div>'))

    if transcript_data and transcript_data.get("segments"):
        rows = []
        for seg in transcript_data["segments"]:
            sp = seg.get("speaker", "")
            display = escape(speaker_names.get(sp, "") or sp)
            color = color_map.get(sp, "#cdd6f4")
            ts = _format_timestamp(seg["start"])
            text = escape(seg.get("text", ""))
            speaker_cell = f'<span class="speaker" style="color: {color};">{display}</span>' if display else ""
            rows.append(
                f'<div class="seg">'
                f'<span class="ts">{ts}</span>'
                f'{speaker_cell}'
                f'<span class="text">{text}</span>'
                f'</div>'
            )
        sections.append(_section("Transcript", "\n".join(rows)))
    else:
        sections.append(_section("Transcript", '<p style="color: #a6adc8;">No transcript available.</p>'))

    body = "\n".join(sections)
    duration_str = _format_duration(duration) if duration else ""

    meta_line = ""
    parts = []
    if date_str:
        parts.append(date_str)
    if duration_str:
        parts.append(f"Duration: {duration_str}")
    if parts:
        meta_line = f'<p class="meta">{" &mdash; ".join(parts)}</p>'

    if speakers:
        chips = []
        for sp in speakers:
            display = escape(speaker_names.get(sp, "") or sp)
            color = color_map[sp]
            chips.append(f'<span class="speaker-chip" style="color: {color};">&#9679; {display}</span>')
        meta_line += f'\n<p class="speakers-row">{" ".join(chips)}</p>'

    return _TEMPLATE.format(title=name, meta=meta_line, body=body)


def _section(title, content):
    return f'<div class="section"><h2>{escape(title)}</h2>{content}</div>'


_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} — TalkTrack Report</title>
<style>
*,*::before,*::after{{box-sizing:border-box}}
body{{
  margin:0; padding:24px 32px;
  background:#1e1e2e; color:#cdd6f4;
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
  font-size:14px; line-height:1.6;
}}
h1{{margin:0 0 4px; font-size:22px; color:#cdd6f4;}}
h2{{margin:0 0 10px; font-size:16px; color:#bac2de; font-weight:600;}}
.meta{{color:#a6adc8; margin:0 0 16px; font-size:13px;}}
.speakers-row{{color:#a6adc8; margin:4px 0 16px; font-size:13px;}}
.speaker-chip{{margin-right:12px;}}
.section{{
  margin-bottom:24px; padding:16px;
  background:#181825; border-radius:8px;
}}
.section p{{margin:0;}}
.action-item{{padding:3px 0;}}
.notes{{white-space:pre-wrap;}}
.seg{{
  display:flex; gap:10px; padding:4px 0;
  border-bottom:1px solid #313244;
  align-items:baseline;
}}
.seg:last-child{{border-bottom:none;}}
.ts{{
  flex-shrink:0; width:72px;
  color:#a6adc8; font-size:12px; font-family:monospace;
}}
.speaker{{
  flex-shrink:0; width:120px;
  font-weight:bold; font-size:13px;
  overflow:hidden; text-overflow:ellipsis; white-space:nowrap;
}}
.text{{flex:1; color:#cdd6f4;}}
@media print{{
  body{{background:#fff; color:#222;}}
  .section{{background:#f5f5f5; border:1px solid #ddd;}}
  .seg{{border-color:#ddd;}}
  .ts,.meta,.speakers-row{{color:#666;}}
  .speaker{{color:inherit !important;}}
  .text{{color:#222;}}
}}
@media(max-width:600px){{
  body{{padding:12px 16px;}}
  .seg{{flex-wrap:wrap; gap:4px;}}
  .speaker{{width:auto;}}
}}
</style>
</head>
<body>
<h1>{title}</h1>
{meta}
{body}
<p style="color:#585b70; font-size:11px; margin-top:32px; text-align:center;">
Generated by TalkTrack
</p>
</body>
</html>"""
