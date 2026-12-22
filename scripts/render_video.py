import asyncio
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path
import edge_tts

OUT_DIR = Path("out")
AUDIO_DIR = OUT_DIR / "tts_parts"
OUT_MP4 = OUT_DIR / "moneysense_short.mp4"
SRT_PATH = OUT_DIR / "captions.srt"
FULL_AUDIO = OUT_DIR / "voice_full.mp3"
CONCAT_LIST = OUT_DIR / "concat.txt"

# 한국어 목소리 선택:
# 여성: "ko-KR-SunHiNeural" / 남성: "ko-KR-InJoonNeural"
VOICE = os.environ.get("TTS_VOICE", "ko-KR-SunHiNeural")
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


def get_audio_duration(path: Path) -> float:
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


def build_audio_and_srt(lines: list[str]) -> float:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    srt_chunks = []
    concat_entries = []
    current_time = 0.0

    for idx, line in enumerate(lines, start=1):
        part_path = AUDIO_DIR / f"part_{idx:02d}.mp3"
        asyncio.run(generate_tts_part(line, part_path))

        duration = get_audio_duration(part_path)
        start = current_time
        end = current_time + duration
        current_time = end

        wrapped = line if len(line) <= 22 else f"{line[:22]}\n{line[22:44]}"
        srt_chunks.append(
            f"{idx}\n{format_srt_time(start)} --> {format_srt_time(end)}\n{wrapped}\n"
        )
        concat_entries.append(f"file '{part_path.resolve().as_posix()}'")

    SRT_PATH.write_text("\n".join(srt_chunks), encoding="utf-8")
    CONCAT_LIST.write_text("\n".join(concat_entries), encoding="utf-8")

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(CONCAT_LIST),
            "-c", "copy",
            str(FULL_AUDIO),
        ],
        check=True,
    )
    return current_time


def render_mp4(total_duration: float) -> None:
    vf = (
        f"subtitles={SRT_PATH.as_posix()}:"
        "force_style='FontName=Noto Sans CJK KR,FontSize=20,"
        "PrimaryColour=&H00FFFFFF,OutlineColour=&H00111827,"
        "Outline=2,Alignment=2,MarginV=220'"
    )

    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi",
        "-i", f"color=c=#0F172A:s=1080x1920:r=30:d={total_duration:.2f}",
        "-i", str(FULL_AUDIO),
        "-vf", vf,
        "-c:v", "libx264",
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
    total_duration = build_audio_and_srt(lines)
    render_mp4(total_duration)
    print(f"렌더링 완료: {OUT_MP4} (자막 {len(lines)}줄, 총 {total_duration:.1f}초)")


if __name__ == "__main__":
    main()
