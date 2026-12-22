import os
from datetime import datetime
from pathlib import Path
from google import genai

# 1. 기본 경로 및 클라이언트 설정
PROMPTS_DIR = Path("prompts")
OUTPUT_FILE = Path("ceo_approval_issue.md")
MODEL_NAME = "gemini-2.5-flash"  # 무료 티어 지원 모델

PROMPT_FILES = [
    "01_trend_researcher.txt",
    "02_legal_reviewer.txt",
    "03_news_curator.txt",
    "04_quiz_reviewer.txt",
    "05_system_qa.txt",
    "06_story_writer.txt",
    "07_visual_director.txt",
    "08_video_editor.txt",
    "09_channel_manager.txt",
    "10_data_analyst.txt",
    "11_zero_cost_architect.txt",
    "12_ceo_briefing.txt",
]

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])


def load_prompts() -> dict[str, str]:
    """prompts/ 폴더의 12개 파일을 모두 읽어 검증한다."""
    prompts = {}
    missing = []
    empty = []

    for filename in PROMPT_FILES:
        path = PROMPTS_DIR / filename
        if not path.exists():
            missing.append(filename)
            continue
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            empty.append(filename)
            continue
        prompts[filename] = text

    if missing or empty:
        raise RuntimeError(
            f"프롬프트 검증 실패! 누락: {missing}, 빈 파일: {empty}"
        )
    return prompts


def run_agent(system_prompt: str, user_input: str) -> str:
    """지정된 시스템 프롬프트로 Gemini API를 1회 호출한다."""
    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=user_input,
        config={"system_instruction": system_prompt},
    )
    return (response.text or "").strip()


def main():
    prompts = load_prompts()
    today = datetime.now().strftime("%Y-%m-%d")

    # TODO: 실제 운영 시에는 update_news.py가 만든 JSON/텍스트 파일에서 읽어오도록 교체
    raw_news = os.environ.get(
        "TODAY_NEWS",
        "기준금리 동결 및 예적금 금리 변동 이슈 (테스트용 샘플 뉴스)",
    )
    qa_log = os.environ.get("QA_LOG", "GitHub Actions 빌드 정상 (샘플 로그)")
    perf_data = os.environ.get("PERF_DATA", "데이터 미입력 (초기 회차)")

    # --- Step 1: 리서치 · 큐레이션 · 점검 ---
    trend_out = run_agent(prompts["01_trend_researcher.txt"], f"오늘의 주제: {raw_news}")
    news_out = run_agent(prompts["03_news_curator.txt"], f"원본 뉴스: {raw_news}")
    quiz_out = run_agent(prompts["04_quiz_reviewer.txt"], f"큐레이션 결과:\n{news_out}")
    qa_out = run_agent(prompts["05_system_qa.txt"], f"시스템 로그:\n{qa_log}")

    # --- Step 2: 숏폼 대본 작성 & 법무·컴플라이언스 검수 ---
    story_draft = run_agent(
        prompts["06_story_writer.txt"],
        f"[오늘의 뉴스]\n{news_out}\n\n[트렌드 가이드]\n{trend_out}",
    )
    legal_out = run_agent(prompts["02_legal_reviewer.txt"], story_draft)

    # --- Step 3: 제작 패키지 (비주얼 · 편집 · 채널) ---
    visual_out = run_agent(prompts["07_visual_director.txt"], legal_out)
    editor_out = run_agent(prompts["08_video_editor.txt"], legal_out)
    channel_out = run_agent(
        prompts["09_channel_manager.txt"],
        f"[확정 대본]\n{legal_out}\n\n[뉴스 요약]\n{news_out}",
    )

    # --- Step 4: 데이터 분석 · 0원 점검 ---
    analyst_out = run_agent(prompts["10_data_analyst.txt"], f"성과 데이터: {perf_data}")
    cost_out = run_agent(
        prompts["11_zero_cost_architect.txt"],
        f"일일 에이전트 호출 수: 12회 / 모델: {MODEL_NAME}",
    )

    # --- Step 5: CEO 최종 브리핑 카드 ---
    ceo_briefing = run_agent(
        prompts["12_ceo_briefing.txt"],
        f"[뉴스]\n{news_out}\n\n[법무 검수 결과]\n{legal_out}\n\n"
        f"[채널 메타데이터]\n{channel_out}\n\n[비용 점검]\n{cost_out}",
    )

    # GitHub Issue 본문용 마크다운 조합
    issue_md = f"""# [CEO 승인 대기] {today} 머니센스 숏폼 제작 패키지

{ceo_briefing}

---

## 대표님 결정 체크리스트
- [ ] **승인** (영상 합성 및 인스타·유튜브 업로드 진행)
- [ ] **반려** (댓글에 수정 사유 작성)

<details>
<summary>📂 12인 전체 산출물 펼쳐보기</summary>

### ① 트렌드 리서처
{trend_out}

### ② 법무 · 컴플라이언스 검수관
{legal_out}

### ③ 뉴스 큐레이터
{news_out}

### ④ 퀴즈 출제위원
{quiz_out}

### ⑤ 시스템 QA
{qa_out}

### ⑥ 스토리 작가 (초안)
{story_draft}

### ⑦ 비주얼 디렉터
{visual_out}

### ⑧ 영상 편집자
{editor_out}

### ⑨ 채널 매니저
{channel_out}

### ⑩ 데이터 분석가
{analyst_out}

### ⑪ 0원 아키텍트
{cost_out}

</details>
"""
    OUTPUT_FILE.write_text(issue_md, encoding="utf-8")
    print(f"완료: {OUTPUT_FILE} 생성됨")


if __name__ == "__main__":
    main()
