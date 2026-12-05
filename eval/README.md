# 평가 (Demo Day 대비)

`lawscope eval run`이 정답 파일과 도구 결과를 비교해 표로 출력합니다(PROMPT §8).
정답 파일은 **업무 자료이므로 `eval/answers/` 폴더에 둡니다. 이 폴더는 git에 올라가지 않습니다**(공개 저장소).
빈 양식은 `eval/templates/`에 있습니다. 엑셀에서 열고 저장할 때 "CSV UTF-8" 형식으로 저장하세요.

## 1. 주제 목록 — `eval/answers/topics.csv`

| 열 | 필수 | 설명 |
|---|---|---|
| topic_id | ✓ | 주제 식별자(영문·숫자), 예: `T1` |
| module | ✓ | `M1`(의안) 또는 `M2`(개정 이력) |
| query | ✓ | M1: 검색 질의. M2: 법령명 |
| from_term, to_term | | M1: 대수 범위(숫자) |
| from_date, to_date | | M1: 제안일 범위 `YYYY-MM-DD` |
| article | | M2: 조 번호(예: `제9조`) |
| keyword | | M2: 키워드(예: `투표관리관`) |

## 2. M1 정답 — `eval/answers/m1_answers.csv`

내가 확정한 **관련 의안 목록**입니다. 한 줄에 의안 하나.

| 열 | 필수 | 설명 |
|---|---|---|
| topic_id | ✓ | topics.csv의 주제 |
| bill_no | ✓ | 의안번호(원천 값) |
| relevant | | `1` 관련(기본), `0` 명시적으로 무관 |
| note | | 메모 |

측정값
- **찾은 건수**: 도구 상위 20건 중 정답(relevant=1)에 있는 의안 수
- **관련 없는 건수**: 도구 상위 20건 중 정답에 없는 의안 수 (정답 목록이 빠짐없이 작성됐다고 가정)
- 재현율: 찾은 건수 ÷ 정답 의안 수
- 소요 시간(검색 + 요약), 10분 초과 시 실패

## 3. M2 정답 — `eval/answers/m2_answers.csv` (마일스톤 4에서 측정 구현)

개정 회차별 **통과 의안**입니다. 한 줄에 회차 하나.

| 열 | 필수 | 설명 |
|---|---|---|
| topic_id | ✓ | topics.csv의 주제(module=M2) |
| prom_date | ✓ | 공포일 `YYYY-MM-DD` |
| prom_no | ✓ | 공포번호 |
| bill_no | | 가결된 의안번호(타법개정 등으로 없으면 빈칸) |
| note | | 메모 |

측정값: 회차별 의안번호가 도구 결과와 일치하는 건수

## 4. M3 정답 — 후순위 (M3 착수 시 정의)

## 5. 결과

`eval/results/eval_<날짜>.md`에 저장되고 터미널에 표로 나옵니다.
`eval/results/`의 임베딩 비교 결과(`embed_bench_*.md`)는 공개 의안 정보만 담고 있어 저장소에 올라갑니다.
정답과 비교한 평가 결과(`eval_*.md`)에는 업무 주제가 들어가므로 **git에 올라가지 않도록** `.gitignore`에 넣었습니다.
