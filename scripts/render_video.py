import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

OUT_DIR = Path("out")
OUT_MP4 = OUT_DIR / "moneysense_short.mp4"
SRT_PATH = OUT_DIR / "captions.srt"


def fetch_issue_body() -> str:
    """환경변수 ISSUE_BODY 우선, 없으면 GitHub API로 이슈 본문을 가져온다."""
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
    """이슈 본문에서 법무 검수 통과 대본 또는 브리핑 문장을 추출한다."""
    # 1) 12인 산출물 중 '② 법무 · 컴플라이언스 검수관' 섹션 우선 탐색
    match = re.search(
        r"### ② 법무 · 컴플라이언스 검수관\s*(.*?)(?=\n### |\n</details>|\Z)",
        body,
        flags=re.S,
    )
    source = match.group(1) if match else body

    # 마크다운 기호/코드블록 정리 후 짧은 자막 단위로 분할
    cleaned = re.sub(r"```.*?```", "", source, flags=re.S)
    cleaned = re.sub(r"[#>*`\-]+", " ", cleaned)
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?。])\s+|\n+", cleaned)
        if len(s.strip()) >= 4
    ]
    return sentences[:10] or ["오늘의 머니센스 금리·투자 핵심 요약입니다."]


def format_srt_time(seconds: float) -> str:
    ms = int(round((seconds - int(seconds)) * 1000))
    total = int(seconds)
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(lines: list[str], sec_per_line: float = 3.0) -> str:
    chunks = []
    for idx, line in enumerate(lines, start=1):
        start = (idx - 1) * sec_per_line
        end = idx * sec_per_line
        wrapped = line[:42]
        chunks.append(
            f"{idx}\n{format_srt_time(start)} --> {format_srt_time(end)}\n{wrapped}\n"
        )
    return "\n".join(chunks)


def render_mp4(lines: list[str]) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    duration = max(6.0, len(lines) * 3.0)
    SRT_PATH.write_text(build_srt(lines, sec_per_line=3.0), encoding="utf-8")

    # 무음 오디오 + 딥네이비 배경 + SRT 자막 합성 (러너 폰트 경로는 환경에 맞게 조정)
    vf = f"subtitles={SRT_PATH.as_posix()}:force_style='FontSize=20,PrimaryColour=&H00FFFFFF,OutlineColour=&H00111827,Outline=2,Alignment=2,MarginV=180'"

    cmd = [
        "ffmpeg",
        "-y",
        "-f", "lavfi",
        "-i", f"color=c=#0F172A:s=1080x1920:r=30:d={duration}",
        "-f", "lavfi",
        "-i", f"anullsrc=r=44100:cl=stereo:d={duration}",
        "-vf", vf,
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-shortest",
        str(OUT_MP4),
    ]
    subprocess.run(cmd, check=True)


def main() -> None:
    body = fetch_issue_body()
    lines = extract_script_lines(body)
    render_mp4(lines)
    print(f"렌더링 완료: {OUT_MP4} (자막 {len(lines)}줄)")


if __name__ == "__main__":
    main()
