import asyncio
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path
import edge_tts

OUT_DIR = Path("out")
ASSETS_DIR = Path("assets")
CLIPS_DIR = ASSETS_DIR / "clips"
AUDIO_DIR = OUT_DIR / "tts_parts"
SEGMENTS_DIR = OUT_DIR / "video_segments"

OUT_MP4 = OUT_DIR / "moneysense_short.mp4"
SRT_PATH = OUT_DIR / "captions.srt"
FULL_AUDIO = OUT_DIR / "voice_full.mp3"
AUDIO_CONCAT_LIST = OUT_DIR / "audio_concat.txt"
VIDEO_CONCAT_LIST = OUT_DIR / "video_concat.txt"
PLAN_JSON = OUT_DIR / "edit_plan.json"

VOICE = os.environ.get("TTS_VOICE", "ko-KR-InJoonNeural")
VOICE_RATE = "+10%"


def fetch_issue_body() -> str:
    if os.environ.get("ISSUE_BODY"):
        return os.environ["ISSUE_BODY"]

    repo = os.environ["GITHUB_REPOSITORY"]
    issue_number = os.environ["ISSUE_NUMBER"]
    token = os.environ.get("GITHUB_TOKEN", "")
    url = f"https://api.github.com/repos/{repo}/issues/{issue_number}"

    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("body") or ""


def extract_script_lines(body: str) -> list[str]:
    match = re.search(
        r"### ② 법무 · 컴플라이언스 검수관\s*(.*?)(?=\n### |\n</details>|\Z)",
        body,
        flags=re.S,
    )
    source = match.group(1) if match else body

    cleaned = re.sub(r"```.*?```", "", source, flags=re.S)
    cleaned = re.sub(r"[#>*`\-]+", " ", cleaned)
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?。])\s+|\n+", cleaned)
        if len(s.strip()) >= 4
    ]
    return sentences[:10] or ["오늘의 머니센스 금리·투자 핵심 요약입니다."]


async def generate_tts_part(text: str, out_path: Path) -> None:
    communicate = edge_tts.Communicate(text=text, voice=VOICE, rate=VOICE_RATE)
    await communicate.save(str(out_path))


def get_media_duration(path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return max(0.5, float(result.stdout.strip()))


def format_srt_time(seconds: float) -> str:
    ms = int(round((seconds - int(seconds)) * 1000))
    total = int(seconds)
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def classify_beat(index: int, total: int, line: str) -> str:
    if index == 0:
        return "hook"
    if index == total - 1:
        return "cta"
    if any(k in line for k in ["급등", "급락", "충격", "주의", "위험", "손실", "경고", "!", "?"]):
        return "shock"
    return "explain"


def discover_clip_pool() -> dict[str, list[Path]]:
    pool: dict[str, list[Path]] = {
        "hook": [],
        "explain": [],
        "shock": [],
        "cta": [],
        "any": [],
    }
    search_dirs = [d for d in [CLIPS_DIR, ASSETS_DIR] if d.exists()]
    seen: set[Path] = set()

    for base in search_dirs:
        pattern = "*.mp4" if base == CLIPS_DIR else "roblox_bg*.mp4"
        for p in sorted(base.glob(pattern)):
            resolved = p.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            pool["any"].append(p)
            name = p.stem.lower()
            for beat in ("hook", "explain", "shock", "cta"):
                if name.startswith(beat):
                    pool[beat].append(p)
    return pool


def pick_clip_for_beat(pool: dict[str, list[Path]], beat: str, counters: dict[str, int]) -> Path | None:
    candidates = pool.get(beat) or pool.get("any") or []
    if not candidates:
        return None
    idx = counters[beat] % len(candidates)
    counters[beat] += 1
    return candidates[idx]


def find_font_file(prefer_bold: bool = False) -> str | None:
    candidates = (
        [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        ]
        if prefer_bold
        else [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        ]
    )
    for path in candidates:
        if Path(path).exists():
            return path
    return None


def build_audio_and_beats(lines: list[str]) -> list[dict]:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    pool = discover_clip_pool()
    counters = {"hook": 0, "explain": 0, "shock": 0, "cta": 0}

    srt_chunks = []
    audio_concat_entries = []
    beats: list[dict] = []
    current_time = 0.0
    total_lines = len(lines)

    for idx, line in enumerate(lines):
        part_path = AUDIO_DIR / f"part_{idx + 1:02d}.mp3"
        asyncio.run(generate_tts_part(line, part_path))

        duration = get_media_duration(part_path)
        start = current_time
        end = current_time + duration
        current_time = end

        beat = classify_beat(idx, total_lines, line)
        clip = pick_clip_for_beat(pool, beat, counters)

        wrapped = line if len(line) <= 22 else f"{line[:22]}\n{line[22:44]}"
        srt_chunks.append(
            f"{idx + 1}\n{format_srt_time(start)} --> {format_srt_time(end)}\n{wrapped}\n"
        )
        audio_concat_entries.append(f"file '{part_path.resolve().as_posix()}'")
        beats.append(
            {
                "index": idx + 1,
                "beat": beat,
                "start": round(start, 3),
                "end": round(end, 3),
                "duration": round(duration, 3),
                "clip": str(clip) if clip else None,
                "text": line,
            }
        )

    SRT_PATH.write_text("\n".join(srt_chunks), encoding="utf-8")
    AUDIO_CONCAT_LIST.write_text("\n".join(audio_concat_entries), encoding="utf-8")
    PLAN_JSON.write_text(json.dumps(beats, ensure_ascii=False, indent=2), encoding="utf-8")

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(AUDIO_CONCAT_LIST),
            "-c", "copy",
            str(FULL_AUDIO),
        ],
        check=True,
    )
    return beats


def render_segments(beats: list[dict]) -> Path:
    SEGMENTS_DIR.mkdir(parents=True, exist_ok=True)
    video_concat_entries = []

    for b in beats:
        seg_path = SEGMENTS_DIR / f"seg_{b['index']:02d}_{b['beat']}.mp4"
        dur = float(b["duration"])
        clip_path = Path(b["clip"]) if b["clip"] else None

        # 구간별 미세 줌/크롭 변주로 다인 모션 전환감 강화
        zoom_crop = (
            "scale=1160:2060:force_original_aspect_ratio=increase,"
            "crop=1080:1920:(iw-1080)/2:(ih-1920)/2"
            if b["beat"] in ("hook", "shock")
            else "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
        )

        if clip_path and clip_path.exists():
            cmd = [
                "ffmpeg", "-y",
                "-stream_loop", "-1",
                "-i", str(clip_path),
                "-t", f"{dur:.3f}",
                "-vf", f"{zoom_crop},fps=30",
                "-an",
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "23",
                "-pix_fmt", "yuv420p",
                str(seg_path),
            ]
        else:
            cmd = [
                "ffmpeg", "-y",
                "-f", "lavfi",
                "-i", f"color=c=#0F172A:s=1080x1920:r=30:d={dur:.3f}",
                "-vf", "fps=30",
                "-an",
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "23",
                "-pix_fmt", "yuv420p",
                str(seg_path),
            ]
        subprocess.run(cmd, check=True)
        video_concat_entries.append(f"file '{seg_path.resolve().as_posix()}'")

    VIDEO_CONCAT_LIST.write_text("\n".join(video_concat_entries), encoding="utf-8")
    merged_video = OUT_DIR / "bg_merged.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(VIDEO_CONCAT_LIST),
            "-c", "copy",
            str(merged_video),
        ],
        check=True,
    )
    return merged_video


def render_final_mp4(merged_video: Path, total_duration: float) -> None:
    bold_font = find_font_file(prefer_bold=True)
    regular_font = find_font_file(prefer_bold=False)

    vf_parts = [
        "drawbox=x=0:y=0:w=1080:h=1920:color=black@0.38:t=fill",
        "drawbox=x=60:y=110:w=360:h=72:color=#1D4ED8@0.92:t=fill",
    ]
    if bold_font:
        vf_parts.append(
            f"drawtext=fontfile={bold_font}:"
            "text='MONEYSENSE':x=95:y=130:fontsize=34:fontcolor=white"
        )
    vf_parts.append(
        f"subtitles={SRT_PATH.as_posix()}:"
        "force_style='FontName=Noto Sans CJK KR,FontSize=20,"
        "PrimaryColour=&H00FFFFFF,OutlineColour=&H000F172A,"
        "Outline=2.5,Alignment=2,MarginV=260'"
    )
    if regular_font:
        vf_parts.append(
            f"drawtext=fontfile={regular_font}:"
            "text='투자 참고용 콘텐츠이며 최종 판단은 본인 책임입니다.':x=90:y=1775:"
            "fontsize=24:fontcolor=white@0.85"
        )

    cmd = [
        "ffmpeg", "-y",
        "-i", str(merged_video),
        "-i", str(FULL_AUDIO),
        "-vf", ",".join(vf_parts),
        "-t", f"{total_duration:.2f}",
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "22",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "192k",
        "-shortest",
        str(OUT_MP4),
    ]
    subprocess.run(cmd, check=True)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    body = fetch_issue_body()
    lines = extract_script_lines(body)
    beats = build_audio_and_beats(lines)
    total_duration = beats[-1]["end"] if beats else 1.0
    merged_video = render_segments(beats)
    render_final_mp4(merged_video, total_duration)
    print(f"렌더링 완료: {OUT_MP4} (구간 {len(beats)}개, 총 {total_duration:.1f}초)")


if __name__ == "__main__":
    main()
