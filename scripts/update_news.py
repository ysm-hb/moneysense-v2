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
    "gemini-3-flash-preview",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
]

EXCLUDED_MODEL_KEYWORDS = (
    "image",
    "imagen",
    "veo",
    "audio",
    "embedding",
    "tts",
    "live",
)

KST = timezone(timedelta(hours=9))


def is_text_generation_model(model_name):
    """텍스트 및 구조화된 JSON 생성이 가능한 Gemini 모델인지 판별합니다."""
    lowered = (model_name or "").lower()
    if not lowered:
        return False
    return not any(keyword in lowered for keyword in EXCLUDED_MODEL_KEYWORDS)


def fetch_rss_headlines(max_items=9):
    """공개 경제 RSS 피드에서 핵심 헤드라인과 원문 링크만 수집합니다."""
    collected = []
    headers = {"User-Agent": "Mozilla/5.0 MoneySenseBot/1.0"}

    for source_name, feed_url in RSS_FEEDS:
        try:
            req = urllib.request.Request(feed_url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as resp:
                xml_bytes = resp.read()
            root = ET.fromstring(xml_bytes)
            for item in root.findall(".//item"):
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
    """사용 가능한 Gemini 텍스트 모델을 동적 조회 및 후보 목록 순으로 시도하며 JSON 응답을 받아옵니다."""
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.4,
            "responseMimeType": "application/json",
        },
    }
    encoded_body = json.dumps(payload).encode("utf-8")
    last_error = None

    # 1. ListModels를 호출해 현재 API 키에서 generateContent를 지원하는 텍스트 모델을 동적으로 확보합니다.
    discovered_models = []
    try:
        list_url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
        with urllib.request.urlopen(list_url, timeout=15) as list_resp:
            list_data = json.loads(list_resp.read().decode("utf-8"))
            for m in list_data.get("models", []):
                methods = m.get("supportedGenerationMethods") or []
                raw_name = (m.get("name") or "").replace("models/", "")
                if "generateContent" in methods and is_text_generation_model(raw_name):
                    discovered_models.append(raw_name)
    except Exception as e:
        print(f"[안내] 사용 가능 모델 목록 조회 중 경고(기본 후보 목록으로 진행): {e}")

    # 2. 사전 정의된 안정 후보 목록을 우선 배치하고, 동적으로 발견된 텍스트 모델을 이어서 시도합니다.
    ordered_models = []
    for candidate in GEMINI_CANDIDATE_MODELS + discovered_models:
        if candidate and is_text_generation_model(candidate) and candidate not in ordered_models:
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
            with urllib.request.urlopen(req, timeout=60) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                candidates = result.get("candidates") or []
                parts = (((candidates[0] or {}).get("content") or {}).get("parts")) or []
                text_output = (parts[0] or {}).get("text", "")
                cleaned_text = text_output.strip()
                if cleaned_text.startswith("```"):
                    lines = cleaned_text.splitlines()
                    if len(lines) >= 2:
                        cleaned_text = "\n".join(lines[1:-1]).strip()
                return json.loads(cleaned_text), model_name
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

    raise last_error or RuntimeError("모든 Gemini 텍스트 모델 호출에 실패했습니다.")


def generate_moneysense_json(headlines):
    """수집된 헤드라인을 바탕으로 뉴스 3선과 각 뉴스당 3문제(총 9문제)가 담긴 JSON을 생성합니다."""
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise ValueError("환경변수 GEMINI_API_KEY가 설정되어 있지 않습니다.")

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
5. 각 뉴스(article)마다 반드시 퀴즈 3문제(Q1 개념, Q2 실전, Q3 방어)를 생성해 quizzes 배열에 담아주세요.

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
      "quizzes": [
        {{
          "stepLabel": "Q1 개념",
          "question": "이 뉴스의 핵심 경제 용어나 원리를 묻는 기초 질문",
          "subcontext": "기초 개념 이해를 돕는 상황 설명 1문장",
          "options": [
            {{
              "text": "① 가장 정확한 개념 선택지",
              "isBest": true,
              "scoreDelta": 20,
              "gradeTitle": "정확한 개념 이해!",
              "gradeSub": "핵심 원리를 정확히 짚었어요.",
              "moneyBadge": "+20만 원 개념 감각 획득",
              "rankText": "경제 감각 상위 12% 🛡️",
              "explanation": "왜 정답인지 2문장 해설"
            }},
            {{
              "text": "② 헷갈리기 쉬운 오답 선택지",
              "isBest": false,
              "scoreDelta": 5,
              "gradeTitle": "개념을 다시 확인해 봐요!",
              "gradeSub": "핵심 원리를 반대로 이해했어요.",
              "moneyBadge": "-15만 원 오해 시뮬레이션",
              "rankText": "경제 감각 워밍업 단계 🌱",
              "explanation": "왜 오답인지 2문장 해설"
            }},
            {{
              "text": "③ 극단적인 오해 선택지",
              "isBest": false,
              "scoreDelta": 5,
              "gradeTitle": "현실과 다른 시나리오예요!",
              "gradeSub": "경제 원리를 다시 점검해 보세요.",
              "moneyBadge": "-20만 원 오해 시뮬레이션",
              "rankText": "경제 감각 워밍업 단계 🌱",
              "explanation": "왜 오답인지 2문장 해설"
            }}
          ]
        }},
        {{
          "stepLabel": "Q2 실전",
          "question": "실생활 지갑 의사결정을 묻는 10초 시나리오 질문",
          "subcontext": "구체적인 금액과 상황이 담긴 보조 설명 1문장",
          "options": [
            {{
              "text": "① 가장 현명한 실전 선택지",
              "isBest": true,
              "scoreDelta": 30,
              "gradeTitle": "최고의 선택!",
              "gradeSub": "한 줄 칭찬",
              "moneyBadge": "+35만 원 지갑 방어 성공!",
              "rankText": "경제 감각 상위 9% 🛡️",
              "explanation": "왜 이 선택이 가장 유리한지 2문장 해설"
            }},
            {{
              "text": "② 아쉽지만 무난한 선택지",
              "isBest": false,
              "scoreDelta": 15,
              "gradeTitle": "아쉽지만 선방!",
              "gradeSub": "한 줄 피드백",
              "moneyBadge": "-12만 원 기회비용 발생",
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
        }},
        {{
          "stepLabel": "Q3 방어",
          "question": "금융 소비자의 리스크 관리 및 지출 방어 습관을 묻는 질문",
          "subcontext": "장기적 재무 건전성을 점검하는 상황 설명 1문장",
          "options": [
            {{
              "text": "① 가장 안전한 리스크 방어 선택지",
              "isBest": true,
              "scoreDelta": 25,
              "gradeTitle": "완벽한 리스크 방어!",
              "gradeSub": "지갑을 지키는 습관을 실천했어요.",
              "moneyBadge": "+25만 원 리스크 방어 효과",
              "rankText": "경제 감각 상위 10% 🛡️",
              "explanation": "왜 안전한지 2문장 해설"
            }},
            {{
              "text": "② 조금 아쉬운 관리 습관 선택지",
              "isBest": false,
              "scoreDelta": 10,
              "gradeTitle": "조금만 더 꼼꼼히!",
              "gradeSub": "효율을 더 높일 수 있는 여지가 있어요.",
              "moneyBadge": "-10만 원 비효율 발생",
              "rankText": "경제 감각 상위 45% 👍",
              "explanation": "왜 아쉬운지 2문장 해설"
            }},
            {{
              "text": "③ 과도한 빚이나 충동 지출 선택지",
              "isBest": false,
              "scoreDelta": 5,
              "gradeTitle": "재무 건전성 주의!",
              "gradeSub": "무리한 레버리지나 충동 소비는 위험해요.",
              "moneyBadge": "-40만 원 부담 누적 위험",
              "rankText": "경제 감각 워밍업 단계 🌱",
              "explanation": "왜 위험한지 2문장 해설"
            }}
          ]
        }}
      ]
    }}
  ]
}}
"""

    parsed, used_model = call_gemini_with_fallback(api_key, prompt)
    print(f"[정보] 사용된 Gemini 모델: {used_model}")

    if "articles" not in parsed or len(parsed["articles"]) < 1:
        raise ValueError("생성된 JSON에 articles 배열이 비어 있습니다.")

    # 각 뉴스에 quizzes 배열이 누락되거나 비어 있으면 기본 3문제를 채워 안정성을 높입니다.
    for idx, art in enumerate(parsed["articles"]):
        if not isinstance(art.get("quizzes"), list) or len(art["quizzes"]) == 0:
            fallback_quiz = art.get("quiz")
            if isinstance(fallback_quiz, dict) and fallback_quiz.get("options"):
                art["quizzes"] = [fallback_quiz]
            else:
                art["quizzes"] = [
                    {
                        "stepLabel": f"Q{q_num} 점검",
                        "question": f"{art.get('shortTitle', '오늘의 경제 뉴스')} 관련 가장 합리적인 지갑 방어 습관은?",
                        "subcontext": "실생활 재무 건전성을 지키는 관점에서 선택해 보세요.",
                        "options": [
                            {
                                "text": "① 예산과 리스크를 먼저 점검하고 분할·계획적으로 대응한다",
                                "isBest": True,
                                "scoreDelta": 20,
                                "gradeTitle": "현명한 지갑 방어!",
                                "gradeSub": "원칙에 따른 차분한 선택이에요.",
                                "moneyBadge": "+20만 원 방어 감각 획득",
                                "rankText": "경제 감각 상위 12% 🛡️",
                                "explanation": "경제 변수가 커질 때는 충동적인 결정보다 계획과 리스크 점검이 유리합니다."
                            },
                            {
                                "text": "② 계획 없이 한 번에 큰 금액을 투입하거나 지출한다",
                                "isBest": False,
                                "scoreDelta": 5,
                                "gradeTitle": "한 번 더 생각해 봐요!",
                                "gradeSub": "변동성과 지출 부담이 커질 수 있어요.",
                                "moneyBadge": "-15만 원 주의 시뮬레이션",
                                "rankText": "경제 감각 워밍업 단계 🌱",
                                "explanation": "무리한 일시 결정은 예상치 못한 손실이나 지출 압박으로 이어질 수 있습니다."
                            }
                        ]
                    }
                    for q_num in (1, 2, 3)
                ]
        art.setdefault("id", f"news-{idx + 1}")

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
