# LawScope 작업 인수인계 (이어서 작업할 때 먼저 읽기)

- 마지막 갱신: 2026-12-06
- 저장소: https://github.com/hakim210/lawscope (공개 저장소)

## 1. 현재 상태

| 마일스톤 | 내용 | 상태 |
|---|---|---|
| 1 | 질문·조사, PLAN·api_notes·SETUP_KEYS | 완료(승인) |
| 2 | core(저장소, HTTP 캐시, 하이브리드 검색, LLM 클라이언트, 키), 임베딩 비교, 시험판 | 완료 |
| 3 | M1 의안 검색(13~22대 11.8만 건 수집·색인, 웹 화면) | 완료 |
| 4 | M2 개정 이력(연혁·조문 추적·신구 대비·의안 연결·선행법) | 완료, 투표구선관위 시나리오 사용자 확인 |
| 5 | 데모 꾸러미(Windows·Mac), 보안 정책, 사용 안내 | 완료, 동료 3명 배포 전 단계 |
| 6 | M3 해외 법령(Lexifina global-law MCP) | 첫 작동판 완료, 사용자 검토 반영 중 |

- 테스트: `python -m pytest` → 93 통과, 4 건너뜀(실호출·GPU 테스트는 `LAWSCOPE_LIVE=1`, `LAWSCOPE_EMBED=1`일 때만)
- 시연 영상: `dist/LawScope_데모.mp4`(4분 30초, `tools/demo_video.py`로 다시 만듦)
- 꾸러미: `dist/LawScope_Windows.zip`, `dist/LawScope_Mac.tar.gz` (git에 없음, `tools/build_bundle.py`로 다시 만듦)

## 2. 어디에 무엇이 있나

| 알고 싶은 것 | 문서 |
|---|---|
| 원래 요구사항 | `PROMPT.md` |
| 전체 설계, 결정 사항, 마일스톤별 결과(§14.1~14.3) | `docs/PLAN.md` |
| 해외 법령 설계와 결정·실험·검토 반영 기록(§8.1, §11) | `docs/PLAN_M3.md` |
| API별로 확인한 사실(필드, 한도, 함정) | `docs/api_notes.md` |
| 키 발급 / 보안 정책 / 동료용 사용 안내 | `docs/SETUP_KEYS.md`, `docs/SECURITY.md`, `docs/사용안내.md` |
| 설치·명령·꾸러미·영상 만들기 | `README.md` |
| 평가 정답 파일 형식 | `eval/README.md` |
| 커밋 기록(무엇을 왜 바꿨는지) | `git log` |

코드: `src/lawscope/core`(공통), `collectors/`(국회·법제처·foreign/globallaw), `bills/`(M1), `history/`(M2), `foreign/`(M3), `web/`(화면), `cli.py`.

## 3. 지켜 온 작업 규칙

- **비밀 유지**: 저장소는 공개. `.env`·키 값·업무 질의·정답 파일(`eval/answers/`)·사용자 실험 결과(`eval/results/` 중 embed_bench 외)는 올리지 않는다. 커밋 전 스테이징한 diff에서 키 문자열을 검사한다.
- **LLM 전송 고지**: 사용자 대신 확인하지 않는다. 개발 시험은 임시 홈 폴더(별도 DB)에서 한다. 고지 문구의 전송 범위가 바뀌면 `NOTICE_VERSION`을 올려 다시 확인받는다.
- **정확성**: 값을 확인할 수 없으면 "미확인", 추정 금지. 조문 번호는 원문 데이터에서만. 근거 문장은 원문 그대로.
- **커밋**: 작성자 hakim210, 마일스톤·의미 있는 수정마다 테스트 후 커밋·push. 기록을 다시 쓰는 강제 push는 사용자 승인 없이 하지 않는다.
- **경로**: 문서에 개인 PC 경로를 쓰지 않는다(상대 경로).
- **꾸러미**: 빌드가 DB에서 개인 기록(검색·LLM 로그, 고지 확인, 해외·LLM 캐시)을 지우고 키 값 바이트 검사를 통과해야 만들어진다. 코드 수정 후 동료에게 줄 때는 꾸러미를 다시 만든다.

## 4. 알려진 한계·다음 할 일 후보

- M3: LLM(무료 Gemini flash-lite)의 질의 분해가 실행마다 달라질 수 있음(하위 항목 수, 핵심어). 무관 조문이 가끔 섞임. 프랑스처럼 여러 기관·임시 기구가 나눠 맡는 경우는 찾기 어려움. 처음 검색 5~10분(캐시 후 수십 초)
- M3 숫자 대조: 10 이하 낱말·한자 수는 요구하지 않음, 서수 인식. 그 밖의 오탐이 보이면 사례로 테스트 추가
- 사무용 Windows PC 실행은 아직 미확인(맥북 에어 M1에서는 확인: M2 10.7초)
- 법제처 IP 등록이 PC마다 필요한지 미확인
- 평가: M1·M2·M3 정답 파일은 사용자가 아직 넣지 않음(`eval/answers/`)
- `tests/scenarios/kongjik_tupyogu.yaml`(M2) 외에 M3 인수 시나리오는 아직 없음

## 5. 이어서 작업을 맡길 때

새 대화에서 이렇게 말하면 된다:

> lawscope 프로젝트를 이어서 하자. `docs/HANDOFF.md`를 먼저 읽고, 필요하면 `docs/PLAN.md`, `docs/PLAN_M3.md`, `docs/api_notes.md`, `git log`를 참고해 줘. 이번에 할 일: (요청 내용)

피드백이 있으면 결과 파일(예: `eval/results/…md`, 화면 캡처)의 위치와 어떤 점이 이상한지를 함께 알려 주면 된다.
