import os
import json
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

# ==============================================================================
# 머니센스 (MoneySense) 일일 경제 뉴스 자동 업데이트 파이프라인
# 1. 공개 경제 RSS 피드에서 핵심 헤드라인과 원문 링크만 추출 (본문 복제 금지)
# 2. Gemini API를 통해 저작권 침해 없는 100% 창작 비유/지갑분석/퀴즈 JSON 생성
# ==============================================================================

RSS_FEEDS = [
    ("매일경제 경제", "https://www.mk.co.kr/rss/30100041/"),
    ("한국경제 경제", "https://www.hankyung.com/feed/economy"),
    ("연합뉴스 경제", "https://www.yna.co.kr/rss/economy.xml"),
]

GEMINI_CANDIDATE_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
]

KST = timezone(timedelta(hours=9))


def fetch_rss_headlines(max_items=9):
    """공개 RSS에서 최신 경제 뉴스 제목, 출처, 원문 URL만 안전하게 수집합니다."""
    collected = []
    headers = {"User-Agent": "Mozilla/5.0 (compatible; MoneySenseBot/1.0)"}

    for source_name, url in RSS_FEEDS:
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as response:
                xml_data = response.read()
                root = ET.fromstring(xml_data)

                for item in root.findall(".//item")[:4]:
                    title_el = item.find("title")
                    link_el = item.find("link")
                    if title_el is not None and link_el is not None:
                        title = (title_el.text or "").strip()
                        link = (link_el.text or "").strip()
                        if title and link:
                            collected.append({
                                "sourceName": source_name,
                                "rawTitle": title,
                                "sourceUrl": link,
                            })
        except Exception as e:
            print(f"[경고] RSS 수집 실패 ({source_name}): {e}")

        if len(collected) >= max_items:
            break

    return collected[:max_items]


def call_gemini_with_fallback(api_key, prompt):
    """사용 가능한 Gemini 모델을 동적 조회 및 후보 목록 순으로 시도하며 JSON 응답을 받아옵니다."""
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.4,
            "responseMimeType": "application/json",
        },
    }
    encoded_body = json.dumps(payload).encode("utf-8")
    last_error = None

    # 1. ListModels를 호출해 현재 API 키에서 generateContent를 지원하는 모델 목록을 동적으로 확보합니다.
    discovered_models = []
    try:
        list_url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
        with urllib.request.urlopen(list_url, timeout=15) as list_resp:
            list_data = json.loads(list_resp.read().decode("utf-8"))
            for m in list_data.get("models", []):
                methods = m.get("supportedGenerationMethods") or []
                raw_name = (m.get("name") or "").replace("models/", "")
                if "generateContent" in methods and "flash" in raw_name.lower():
                    discovered_models.append(raw_name)
    except Exception as e:
        print(f"[안내] 사용 가능 모델 목록 조회 중 경고(기본 후보 목록으로 진행): {e}")

    # 2. 동적으로 찾은 Flash 모델을 앞세우고, 사전 정의된 후보 목록을 이어서 중복 없이 시도합니다.
    ordered_models = []
    for candidate in discovered_models + GEMINI_CANDIDATE_MODELS:
        if candidate and candidate not in ordered_models:
            ordered_models.append(candidate)

    for model_name in ordered_models:
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={api_key}"
        )
        req = urllib.request.Request(
            endpoint,
            data=encoded_body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                text_output = result["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(text_output), model_name
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="ignore")
            except Exception:
                pass
            print(f"[안내] 모델 {model_name} 호출 실패 (HTTP {e.code}): {err_body[:200]}")
            last_error = RuntimeError(f"{model_name} 호출 실패 (HTTP {e.code})")
        except Exception as e:
            print(f"[안내] 모델 {model_name} 예외 발생: {e}")
            last_error = e

    raise last_error or RuntimeError("모든 Gemini 모델 호출에 실패했습니다.")


def generate_moneysense_json(headlines):
    """Gemini API를 호출해 저작권 안전한 창작 비유 요약 및 시나리오 퀴즈를 생성합니다."""
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY 환경변수가 설정되지 않았습니다.")

    today_str = datetime.now(KST).strftime("%Y.%m.%d")

    prompt = f"""
당신은 한국 최고의 금융·경제 에듀테크 콘텐츠 작가입니다.
아래 오늘({today_str})의 경제 뉴스 헤드라인 목록 중에서 서로 주제가 겹치지 않는 핵심 뉴스 3개를 선정하세요. (예: 금리/대출, 환율/물가, 주식/반도체/부동산 등)

[입력 헤드라인 목록]
{json.dumps(headlines, ensure_ascii=False, indent=2)}

[저작권 및 법적 안전 수칙 - 반드시 준수]
1. 입력된 기사의 문장을 절대 복사하지 말고, 핵심 경제 현상(Fact)만 바탕으로 초등학생도 이해할 수 있는 완전히 새로운 비유와 퀴즈를 100% 창작하세요.
2. 입력에 없는 구체적 통계 수치를 임의로 지어내지 마세요.
3. 특정 주식 종목 매수/매도 추천(투자 자문)은 절대 금지하며, 교육용 재무 의사결정 시뮬레이션으로 작성하세요.
4. analogySummary 안에는 반드시 terms 객체의 키(2개)를 {{{{용어}}}} 형태로 감싸서 포함하세요. (예: {{{{기준금리}}}})

반드시 아래 JSON 스키마와 100% 동일한 구조로만 응답하세요. 순수 JSON만 출력하세요.

{{
  "updatedAt": "{today_str}",
  "articles": [
    {{
      "id": "news-1",
      "category": "금리",
      "sourceName": "입력된 sourceName",
      "sourceUrl": "입력된 sourceUrl",
      "shortTitle": "25자 이내 핵심 요약 제목",
      "headline": "재구성한 깔끔한 뉴스 헤드라인",
      "analogySummary": "초등학생도 이해하는 2~3문장 비유 번역 ({{{{용어1}}}}, {{{{용어2}}}} 포함)",
      "terms": {{
        "용어1": "실생활 비유 설명 2문장",
        "용어2": "실생활 비유 설명 2문장"
      }},
      "impacts": {{
        "newbie": {{
          "badge": "4글자 배지",
          "badgeType": "positive 또는 warning 또는 neutral",
          "metrics": [
            {{"label": "수입", "value": "짧은 변화 ↗", "tone": "good"}},
            {{"label": "지출", "value": "짧은 변화", "tone": "neutral"}},
            {{"label": "자산 전략", "value": "핵심 전략", "tone": "good"}}
          ],
          "detail": "사회초년생 통장에 생기는 변화 2문장",
          "action": "지금 당장 할 일 1가지 구체적 행동"
        }},
        "worker": {{
          "badge": "4글자 배지",
          "badgeType": "warning",
          "metrics": [
            {{"label": "수입", "value": "짧은 변화", "tone": "neutral"}},
            {{"label": "지출", "value": "짧은 변화 ↗", "tone": "bad"}},
            {{"label": "자산 전략", "value": "핵심 전략", "tone": "good"}}
          ],
          "detail": "영끌 직장인(대출/부동산) 통장에 생기는 변화 2문장",
          "action": "지금 당장 할 일 1가지 구체적 행동"
        }},
        "investor": {{
          "badge": "4글자 배지",
          "badgeType": "positive",
          "metrics": [
            {{"label": "수익 기회", "value": "짧은 변화 ↗", "tone": "good"}},
            {{"label": "주의점", "value": "짧은 변화", "tone": "bad"}},
            {{"label": "자산 전략", "value": "핵심 전략", "tone": "good"}}
          ],
          "detail": "개미 투자자(주식/ETF) 계좌에 생기는 변화 2문장",
          "action": "지금 당장 할 일 1가지 구체적 행동"
        }},
        "single": {{
          "badge": "4글자 배지",
          "badgeType": "warning",
          "metrics": [
            {{"label": "생활비", "value": "짧은 변화 ↗", "tone": "bad"}},
            {{"label": "주거비", "value": "짧은 변화", "tone": "neutral"}},
            {{"label": "자산 전략", "value": "핵심 전략", "tone": "good"}}
          ],
          "detail": "자취생(생활비/물가) 지갑에 생기는 변화 2문장",
          "action": "지금 당장 할 일 1가지 구체적 행동"
        }}
      }},
      "quiz": {{
        "question": "실생활 돈 감각을 묻는 10초 시나리오 질문",
        "subcontext": "구체적인 금액과 상황이 담긴 보조 설명 1문장",
        "options": [
          {{
            "text": "① 가장 현명한 선택지",
            "isBest": true,
            "scoreDelta": 30,
            "gradeTitle": "최고의 선택!",
            "gradeSub": "한 줄 칭찬",
            "moneyBadge": "+30만 원 방어 성공!",
            "rankText": "경제 감각 상위 10% 🛡️",
            "explanation": "왜 이 선택이 가장 유리한지 2문장 해설"
          }},
          {{
            "text": "② 아쉽지만 무난한 선택지",
            "isBest": false,
            "scoreDelta": 15,
            "gradeTitle": "아쉽지만 선방!",
            "gradeSub": "한 줄 피드백",
            "moneyBadge": "-10만 원 기회비용 발생",
            "rankText": "경제 감각 상위 40% 👍",
            "explanation": "왜 아쉬운지 2문장 해설"
          }},
          {{
            "text": "③ 위험하거나 손해 보는 선택지",
            "isBest": false,
            "scoreDelta": 5,
            "gradeTitle": "지갑 위기 경보!",
            "gradeSub": "한 줄 경고",
            "moneyBadge": "-45만 원 손실 위험",
            "rankText": "경제 감각 워밍업 단계 🌱",
            "explanation": "왜 위험한지 2문장 해설"
          }}
        ]
      }}
    }}
  ]
}}
"""

    parsed, used_model = call_gemini_with_fallback(api_key, prompt)
    print(f"[정보] 사용된 Gemini 모델: {used_model}")

    if "articles" not in parsed or len(parsed["articles"]) < 1:
        raise ValueError("생성된 JSON에 articles 배열이 비어 있습니다.")
    return parsed


def main():
    print("1. 경제 뉴스 RSS 헤드라인 수집 시작...")
    headlines = fetch_rss_headlines(max_items=9)
    if not headlines:
        print("[중단] 수집된 RSS 뉴스가 없어 기존 news-data.json을 유지합니다.")
        return

    print(f"2. 수집 완료 ({len(headlines)}건) -> Gemini API 창작 변환 중...")
    daily_data = generate_moneysense_json(headlines)

    output_path = os.path.join(os.path.dirname(__file__), "..", "news-data.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(daily_data, f, ensure_ascii=False, indent=2)

    print(f"3. 성공! {output_path} 파일이 업데이트되었습니다. ({daily_data.get('updatedAt')})")


if __name__ == "__main__":
    main()
