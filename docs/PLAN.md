# LawScope 구현 계획 (PLAN.md) — v0.2

- 작성일: 2026-12-05
- 상태: **승인됨 (2026-12-05, §17 전 항목)**. 배포 경로는 공개 저장소의 GitHub Releases.
- 근거 자료: `docs/api_notes.md` (API 필드·제약은 모두 거기서 가져옴)
- 표기: **[결정 필요]** = 승인 시 확정할 항목, **미확인** = 확인 못 한 사실, **(추정)** = 계산·판단으로 낸 값

---

## 0. 확정된 결정 사항 (2026-12-05 질의응답)

| 번호 | 내용 |
|---|---|
| A1 | 의안 수집 범위: 제13대 ~ 제22대(진행 중 포함) |
| A2 | 최초 전체 수집은 수 시간 허용, 이후 주 1회 증분 수집은 수 분 목표 |
| A3 | 의안 본문은 국회 API 텍스트(`BPMBILLSUMMARY`) 사용. likms 원문 일괄 수집은 robots.txt 금지로 하지 않음. HWP/PDF 변환(kordoc)은 사용자가 올린 파일에만. OCR 제외 |
| A4 | API에 없는 정보는 약관·robots.txt를 확인한 뒤 웹 수집을 대안으로 검토 |
| B1 | LLM 용도: 번역, 요약, 질의 분해, 근거 기반 설명 |
| B2 | M1 요약은 질의와 무관하게 생성해 캐시 |
| B3 | 대수와 날짜를 **함께** 지정할 수 있고, 두 조건의 교집합으로 좁힘 |
| B4 | 해외 기본 대상: 국가(연방) 법률 + 헌법. 주법은 요청 시 |
| C1 | 개발 PC와 다른 PC(사무용)에서 사용. 인터넷·API 사용 가능 |
| C2 | 개발 PC: RTX 5070 Ti, RAM 31GB. 사무용 PC: CPU 전용, 성능 제한 |
| C3 | LLM: Claude·OpenAI·Gemini 교체 가능. 예산 월 약 US$20 |
| C5 | Demo는 `.env`, 배포판 `setup`은 OS 키체인 기본 + `.env` 대안 |
| C6 | 동료에게는 pip/exe 대신 웹페이지처럼 쓰는 HTML 화면으로 제공. 상시 켜 둔 PC는 불가 → 클라우드(②) 또는 휴대용 꾸러미(③)만 검토 |
| D1 | GitHub `hakim210/lawscope` 저장소로 관리 |
| F1 | **사용 PC는 Windows와 macOS(Apple Silicon, arm64) 둘 다** (2026-12-05 확인). 꾸러미·안내·경로·키 저장을 두 OS 모두 지원 |
| E1 | **M1·M2를 먼저 데모 수준으로 완성하고, M3(해외)는 그 뒤에 기능으로 추가** (2026-12-05 결정). M3 조사 결과는 api_notes §3에 기록만 해 둠 |

---

## 1. 전체 구조

```text
            ┌─────────────── 사용자 화면 ────────────────┐
            │  웹 UI (FastAPI + Jinja2 + htmx)   CLI (Typer) │
            └───────────────┬───────────────────────────┘
                            │ (둘 다 같은 서비스 함수 호출)
      ┌─────────────┬───────┴───────┬─────────────┐
      │ bills (M1)  │ history (M2)  │ foreign (M3)│   ← 서로 import 금지
      └──────┬──────┴───────┬───────┴──────┬──────┘
             │      core 데이터 구조 (models)      │
      ┌──────┴──────────────┴──────────────┴──────┐
      │ core: store · search · llm_client · keys ·  │
      │       http(캐시·재시도·호출제한) · output · timing │
      └──────┬──────────────────────────────┬─────┘
             │                              │
      collectors/assembly.py, moleg.py   collectors/foreign/{us,uk,de,fr,jp,eu,…}.py
             │                              │
      국회 열린국회정보 API · 법제처 API      해외 법령 소스
```

### 1.1 디렉터리

```text
lawscope/
  src/lawscope/
    core/
      models.py       # 공통 데이터 구조 (의안, 법령 연혁, 조문, 해외 조문, 출처, 상태)
      store.py        # SQLite 연결·스키마·마이그레이션
      http.py         # 캐시·원본 보관·재시도·호출 제한·출처 기록
      search.py       # BM25(FTS5) + 임베딩(sqlite-vec) 하이브리드, 근거 문장 선택
      embed.py        # 임베딩 모델 로딩 (GPU/CPU, ONNX)
      tokenize_ko.py  # Kiwi 형태소 토큰화
      llm_client.py   # Claude/OpenAI/Gemini 단일 진입점, 전송 로그, 예산 상한
      keys.py         # 키 조회·저장(.env/키체인)·점검
      output.py       # 터미널 표, Markdown, CSV/HTML/DOCX 내보내기
      timing.py       # 모듈별 소요 시간 로그
      config.py       # 설정 파일(lawscope.toml) 로딩
    collectors/
      assembly.py     # 국회 API
      moleg.py        # 법제처 API
      foreign/        # us.py uk.py de.py fr.py jp.py eu.py (+ ca.py au.py nz.py)
    bills/            # M1
    history/          # M2
    foreign/          # M3
    web/              # FastAPI 앱, 템플릿, 정적 파일
    cli.py
  tests/
    unit/ integration/ scenarios/ fixtures/
  eval/
  docs/
  pyproject.toml  README.md  .env.example  lawscope.toml.example
```

- 모듈 간 의존 규칙: `bills`·`history`·`foreign`은 `core`와 `collectors`만 import한다. 서로 import하면 테스트에서 실패하도록 import 규칙 검사(`tests/unit/test_import_rules.py`)를 둔다.
- 연결 기능(예: M2 결과의 의안번호를 M1 표로 보기)은 `core.models`의 `Bill` 구조로 주고받는다.

---

## 2. 기술 선택

| 영역 | 선택 | 근거 | 대안 |
|---|---|---|---|
| 언어 | Python 3.11+ (개발 PC 3.13.5) | 요구사항 | — |
| CLI | Typer | 요구사항 예시, 타입 힌트 기반 | Click |
| 웹 UI | FastAPI + Jinja2 + htmx | Node 빌드 없이 서버 렌더링 HTML. 같은 서비스 함수를 CLI와 공유. 동료는 브라우저만 쓰면 됨 | Streamlit(배포·커스터마이즈 제약), React(빌드 체인 필요) |
| HTTP | httpx + tenacity | 동기/비동기 모두, 재시도·백오프 | requests |
| 데이터 검증 | pydantic v2 | 응답 필드 누락·단건 객체/배열 혼재 처리 | dataclasses |
| 저장소 | SQLite 단일 파일 | 요구사항. 배포 시 파일 하나로 인덱스 전달 가능 | — |
| 전문 검색 | SQLite FTS5 + `bm25()` | 개발 PC에서 FTS5·trigram 동작 확인 | — |
| 한국어 토큰화 | kiwipiepy **0.24.1 고정** | Apache-2.0, Windows 휠, Java 불필요. 0.25.x는 yanked | — |
| 벡터 저장 | sqlite-vec 0.1.9 고정 | SQLite 파일 하나에 FTS5와 함께 보관 | faiss-cpu(별도 파일), LanceDB |
| 임베딩(한국어) | `dragonkue/snowflake-arctic-embed-l-v2.0-ko` | 법률 셋(LawIRKo) 포함 한국어 리더보드 상위, Apache-2.0 | `nlpai-lab/KURE-v1`(MIT) |
| 임베딩(해외, M3 단계에서) | `BAAI/bge-m3` | 100개 이상 언어, 공식 ONNX, MIT | Qwen3-Embedding-0.6B |
| 문서 변환 | kordoc(Node) 선택 설치, 없으면 pypdf/pdfplumber | HWP 지원은 kordoc이 사실상 유일 | — |
| LLM | Anthropic/OpenAI/Gemini 공식 SDK | 요구사항 | — |
| 키 저장 | keyring(Windows 자격 증명 관리자) + python-dotenv | C5 | — |
| 내보내기 | csv(표준), Jinja2 HTML, python-docx | 요구사항 | — |
| 테스트 | pytest, respx(HTTP 모킹) | 녹화한 실제 응답으로 오프라인 테스트 | — |

### 2.1 임베딩 모델 선택 근거와 운영 방식

- 한국어 의안 검색은 정확도가 가장 중요하므로 법률 셋 점수가 가장 높은 snowflake-ko를 기본으로 한다(api_notes §5.1).
  - 주의: 학습 시 1300토큰 상한 → 문서를 **문단(약 3~5문장) 단위 청크**로 나눠 임베딩한다.
- 해외 법령(M3, 후순위)은 원문 언어(영·독·불·일)이므로 다국어 모델 bge-m3를 M3 단계에서 추가한다. snowflake-ko의 독·불·일 성능은 **미확인**이다. 데모 단계(M1·M2)에는 한국어 모델 하나만 쓴다.
- **쿼리와 문서는 같은 모델로 임베딩해야 한다.** 그래서
  - 문서 임베딩(인덱싱)은 개발 PC(GPU)에서 하고, 완성된 SQLite 파일을 배포한다.
  - 사무용 PC는 짧은 질의 1건만 CPU로 인코딩한다. ONNX int8 변환본을 쓴다(공식 ONNX가 없는 snowflake-ko는 직접 변환. 정확도 손실과 CPU 속도는 마일스톤 2에서 측정).
- 배포 용량을 줄여야 하면 bge-m3 하나로 통일하는 안을 대안으로 둔다(한국어 점수 79.30 vs 82.14).

### 2.2 마일스톤 2 측정 결과 (2026-12-05, `eval/results/embed_bench_20261205.md`)

- 코퍼스: 제20~22대 법률안 제안이유 4,768건(선거·정당·정치자금 관련 의안 전부 + 무관 의안 3,000건), 질의 7개
- **정확도는 정답 목록이 없어 계산하지 않았다.** 상위 목록을 보면 네 모델 모두 질의와 맞는 의안을 상위에 올렸고, 1024차원 세 모델(snowflake-ko, KURE-v1, bge-m3)끼리는 상위 10건이 63~79% 겹쳤다. e5-small은 '여성 비례대표후보 순번' 질의에서 1위 근거 문장이 질의와 어긋났다(권역별 비례대표 문장).
- 속도(개발 PC): GPU 색인 4,768건 약 60초 → 13~22대 전체 약 11.8만 건은 약 25분(추정). CPU 문서 인코딩은 2.7건/s(568M 모델)라 **사무용 PC에서 색인은 하지 않는다**(전체 약 12시간 추정).
- DB 크기: 4,768건에 63MB(float32 벡터) → 전체 약 1.5GB(추정). 마일스톤 3에서 int8 벡터 저장을 시험해 크기를 줄인다.
  - **결과(마일스톤 3, 2026-12-05)**: 전체 색인(117,472건, 청크 206,968개) DB 2.18GB(float32) → **1.52GB(int8)**. 벡터 848MB → 221MB.
    질의 20개 비교: 하이브리드 상위 20건 겹침 평균 19.9/20, 상위 10건 9.8/10, 벡터 검색 시간 0.71초 → 0.48초. **int8을 기본 저장 형식으로 채택.**
- ONNX int8 질의 인코더(snowflake-ko, 569MB): 원본 대비 코사인 0.966~0.969, **하이브리드 검색 상위 10건 일치 평균 96%(최저 90%)**, 질의 1건 0.01초(개발 PC CPU).
- **결정(제안)**: 기본 모델은 snowflake-ko 유지. 색인은 개발 PC GPU(fp16), 사무용 PC 질의는 ONNX int8. 정답 목록이 생기면(마일스톤 3 평가) KURE-v1·bge-m3와 다시 비교한다.

---

## 3. 배포 방식 비교 (② 클라우드 vs ③ 휴대용 꾸러미)

| 항목 | ② 클라우드 호스팅 | ③ 휴대용 꾸러미(더블클릭 → 브라우저) |
|---|---|---|
| 동료가 하는 일 | 주소 접속, 로그인 | 압축 풀기 → 시작 파일 실행(Windows `.bat`, Mac `.command`) → 브라우저 자동 열림 |
| OS별 꾸러미 | 불필요 | **Windows(x64)용 zip과 Mac(arm64)용 tar.gz 두 벌**. Windows: python.org 임베드용 Python, Mac: python-build-standalone(SHA256 검증, 공개 2주 이상 지난 릴리스로 고정) |
| 설치 | 없음 | 없음(내장 Python 포함, 관리자 권한 불필요 목표) |
| 서버 비용 | 매월 발생. 568M 모델을 올리려면 RAM 4GB 이상 인스턴스 필요(추정). 가격 **미확인** | 없음 |
| 법제처 IP 등록 | 서버 고정 IP 1개 등록. 단 PaaS 다수는 고정 출구 IP가 없거나 유료(**미확인**) | **PC마다 IP 등록 필요할 수 있음**. 사무실 공용 출구 IP면 1회로 끝날 가능성(**미확인**) |
| 키 관리 | 서버가 키 보유 → "배포판은 키 미포함, 각자 발급" 원칙과 충돌. 각자 키 입력 방식이면 서버에 남의 키를 보관하게 됨 | 원칙대로 각자 발급·입력(`setup` 화면). 키는 자기 PC 키체인에만 |
| LLM 예산 | 동료 전체가 한 예산(월 $20)을 나눠 씀 | 각자 자기 키·예산 |
| 프라이버시(§3.1 "로컬 수행") | 질의문이 클라우드 서버에 저장됨 → **원칙과 어긋남** | 원칙 충족 |
| 보안 | 공개 서버이므로 인증·남용 방지 필요 | 127.0.0.1에만 열림 |
| 데이터 갱신 | 서버에서 한 번 | 각자 증분 수집(API 직접) 또는 주 1회 DB 파일 받기 |
| 사무용 PC 성능 | 무관 | 질의 인코딩만 CPU로(속도 측정 필요) |
| 크기 | — | 데모(M1·M2) 약 1.5~2GB(추정: Python+라이브러리 0.5GB, 한국어 모델 int8 약 0.6GB, DB 0.5~1GB). M3 추가 시 +0.6GB 이상 |
| 위험 | 비용·운영·인증 구현 | 사내 보안 정책이 미서명 실행 파일을 막을 수 있음(**미확인**), Windows SmartScreen 경고, Mac Gatekeeper 격리(시작 스크립트가 폴더의 격리 속성을 제거하도록 함) |

### 3.1 시험판 점검 결과 (2026-12-05)

| 항목 | Mac (Apple M1, 16GB, macOS 26.3.1) | Windows (개발 PC와 같은 사양으로 보임) |
|---|---|---|
| 설치 없이 실행 | 통과 | 통과 |
| 국회 API | 통과 175ms | 통과 176ms |
| 법제처 API(IP 등록 오류) | 통과 | 통과 |
| ONNX int8 질의 1건 | 0.02s | 0.01s |
| ONNX int8 문서 인코딩 | 2.9건/s | 13.7건/s |
| 로컬 웹페이지 | 통과 | 통과 |

- 결론: 꾸러미 방식(③)은 Mac·Windows에서 동작. 질의 속도는 충분, 사무용 PC 색인은 불가 → 색인 배포 방식 유지.
- **미확인**: (a) 성능이 낮은 실제 Windows 사무용 PC와 사내 보안 정책, (b) 법제처 IP 등록이 PC·네트워크마다 필요한지(두 점검이 같은 네트워크였는지 확인 필요).

**권장: ③ 휴대용 꾸러미.** 프라이버시 원칙과 "키는 각자 발급" 원칙을 그대로 지키고 월 비용이 없다. 웹 앱 코드는 같으므로 나중에 ②로 옮길 수 있다.
- 마일스톤 2 끝에 **최소 꾸러미 시험판**을 만들어 사무용 PC 1대에서 (a) 실행 차단 여부, (b) 법제처 IP 등록 필요 여부, (c) 질의 속도를 미리 확인한다(위험을 일찍 확인).
- 꾸러미 배포 경로: GitHub Releases(저장소 `hakim210/lawscope`는 **공개** 저장소, 2026-12-05 확인). 의안·법령 데이터는 공개 자료. 단 저장소에 키·업무 질의·평가 정답이 들어가지 않도록 `.gitignore`와 커밋 전 키 검사를 유지한다.
- **[결정 필요: ③ 권장안 승인]**

---

## 4. 공통 데이터 구조 (`core/models.py`)

모든 결과 객체는 출처(`Source`)를 가진다. 번호·날짜 필드는 원천 데이터에서 읽은 값 그대로이며 LLM이 만들거나 고치지 않는다.

```text
Status (enum)
  OK          정상
  UNVERIFIED  "미확인"   연결 실패, 또는 원천에 값이 없음
  NONE        "없음"     규정 부재(해외 법령에 해당 규정 없음)
  ERROR       "오류"     수집·파싱 실패
  NA          "해당 없음" (예: 의결되지 않은 의안의 의결날짜)

Source
  provider: str          "assembly" | "moleg" | "us_uslm" | …
  endpoint: str          서비스코드 또는 URL(키 제거)
  params: dict           (키 제거)
  fetched_at: datetime   조회 시각
  raw_ref: str           원본 보관 경로/해시

Field[T]                 값 + 상태 + 출처를 함께 담는 래퍼
  value: T | None
  status: Status
  source: Source | None

Bill
  bill_id, bill_no, age(대수), name
  proposer_kind ("의원"|"정부"|"위원장"), proposer_text, rep_proposer,
  co_proposer_count: Field[int]
  propose_date, committee, stage: Field[str], stage_basis: str (판정에 쓴 필드)
  plenary_result: Field[str], plenary_date: Field[date]
  prom_date: Field[date], prom_no: Field[str], prom_law_name
  alt_bill_no: Field[str]   (대안반영폐기 시 반영된 대안)
  summary_text: Field[str]  (원문 제안이유·주요내용)
  link_url
  sources: list[Source]

LawVersion (법령 연혁 1회차)
  law_id, mst, law_name, prom_date, prom_no, eff_date, rev_kind(제개정구분명),
  is_other_law_amendment: bool, amending_law_name: Field[str]
  sources

Article (조문)
  law_id, mst, jo_code(6자리), article_no, branch_no, title, text,
  paragraphs: list[{no, text, items:[{no, text, subitems}]}]
  moved_from / moved_to: Field[str]   (법제처 조문이동이전/이후)

ArticleChange
  article_key, from_version, to_version,
  change_type: "신설"|"삭제"|"개정"|"이동"|"분리"|"통합"|"키워드 등장"|"키워드 소멸",
  diff: list[DiffSegment], old_text, new_text

ForeignProvision
  country, jurisdiction_level ("federal"|"state"|"constitution"|"eu"),
  law_title_original, law_title_ko (번역, 표시: "한국어 (원어)"),
  provision_number: Field[str]  (코드로 파싱, 실패 시 "번호 미확인")
  text_original, text_ko: Field[str], number_check: list[Warning]
  sources

EvidenceSentence
  text (원문 그대로), doc_ref, sentence_index, score
```

---

## 5. 저장소 스키마 (`core/store.py`, 초안)

```text
http_cache(url_key PK, provider, endpoint, params_json, status_code, fetched_at, body_path, sha256)
sync_state(provider, scope, last_value, updated_at)        -- 예: (assembly, age=22, last_bill_no)
bills(bill_id PK, bill_no, age, name, proposer_kind, proposer_text, rep_proposer,
      co_proposer_count, propose_date, committee, cmt_result, cmt_date, law_result, law_date,
      plenary_result, plenary_date, prom_date, prom_no, prom_law_name, pass_gubun,
      proc_stage_cd, link_url, updated_at)
bill_summaries(bill_no PK, text, fetched_at)
bill_alt_links(orig_bill_id, alt_bill_id, source)          -- BILL_ID_REF 역인덱스
bill_llm_summary(bill_no PK, provider, model, summary, created_at, prompt_hash)
chunks(chunk_id PK, doc_type, doc_key, chunk_index, text, tokens_ko)
chunks_fts  (FTS5, content=chunks, 컬럼 tokens_ko)
chunks_vec  (sqlite-vec vec0, chunk_id, embedding)
law_versions(law_id, mst PK, law_name, prom_date, prom_no, eff_date, rev_kind, ...)
law_articles(mst, jo_code, article_no, branch_no, title, text_norm, raw_json, PRIMARY KEY(mst, jo_code))
law_lineage(predecessor_law_id, successor_law_id, link_prom_no, basis)  -- 계보 매핑
foreign_docs(country, doc_id, level, title, lang, version_date, source_url, raw_path)
foreign_provisions(country, doc_id, prov_id, number, heading, text, parse_status)
translations(text_sha256, target_lang, provider, model, text_out, created_at)
llm_log(id, ts, provider, model, purpose, input_chars, output_chars, est_cost_usd, request_path)
run_log(id, ts, module, command, duration_s, details_json)
```

- 원본 응답은 `data/raw/<provider>/<yyyy-mm>/<sha256>.json.gz`에 그대로 보관하고, `http_cache`가 가리킨다.
- `data/`는 `.gitignore`에 포함(커밋하지 않음).

---

## 6. 모듈별 공개 함수와 입출력

### 6.1 core

```text
core.http.fetch(provider, url, params, *, cache=True, max_age=None) -> FetchResult
    FetchResult{status_code, json|text, source: Source, from_cache: bool}
    - 키는 로그·캐시 키에서 제거
    - 재시도: 지수 백오프(최대 5회), 429/5xx/네트워크 오류, 법제처 404(간헐) 포함
    - 호출 제한: provider별 동시성·초당 호출 수 설정(lawscope.toml)
    - 국회 API: 브라우저형 User-Agent 기본 지정(api_notes §1.1)

core.store.open_db(path=None) -> Connection;  migrate(conn)

core.tokenize_ko.tokenize(text) -> list[str]           # Kiwi, 사용자 사전(법률 용어) 적용
core.embed.get_encoder(name, device="auto") -> Encoder  # encode_queries / encode_docs
core.search.index_documents(doc_type, docs: Iterable[(doc_key, text)]) -> IndexStats
core.search.hybrid_search(query, doc_type, *, filters, top_k=20) -> list[Hit]
    Hit{doc_key, score, bm25_rank, vec_rank, best_chunk_id}
core.search.select_evidence(query, doc_text, *, k=2) -> list[EvidenceSentence]

core.llm_client.complete(purpose, messages, *, provider=None, model=None, max_tokens) -> LLMResult
    - purpose ∈ {"summary","translate","decompose","explain"} 외에는 거부
    - 호출 전 예산 확인: 이번 달 추정 비용 + 예상 비용 > 상한이면 BudgetExceeded
    - 전송 내용 전문을 logs/llm/<날짜>/<id>.json에 저장, llm_log에 요약 기록
core.llm_client.notice_shown() / show_first_run_notice()

core.keys.get(name) -> str|None;  set(name, value, backend="keyring"|"env");  check_all() -> list[KeyStatus]
    KeyStatus{name, present, valid: bool|None, affects: list[str](제한되는 기능)}

core.output.render_table(rows, columns, fmt="terminal"|"md"|"csv"|"html"|"docx", path=None)
core.timing.timed(module, command)  # 컨텍스트 매니저, run_log 기록
```

### 6.2 collectors

```text
collectors.assembly
  list_bills(age, *, kind="법률안", page_size=1000) -> Iterator[dict]      # TVBPMBILL11
  get_summary(bill_no) -> str|None                                           # BPMBILLSUMMARY
  get_detail(bill_id) -> dict                                                # BILLINFODETAIL
  get_proposers(bill_id) -> list[dict]                                       # BILLINFOPPSR
  list_absorbed_bills(alt_bill_id, age) -> list[dict]                        # TVBPMBILL11 BILL_ID_REF
  list_subcommittee(age) -> Iterator[dict]                                   # TVBPMCONFINFO
  get_files(bill_id) -> dict                                                 # BILLRCPV2 (URL만)
  term_periods() -> list[TermPeriod]                                         # 하드코딩 + nokivirranikoinnk/BILLSESSPROD 교차검증

collectors.moleg
  find_law(name) -> list[LawRef]                       # target=law
  list_versions(law_id) -> list[LawVersion]            # target=eflaw&LID&nw=1,2,3 (전 페이지, MST 중복 제거)
  get_version(mst, eff_date, *, jo=None) -> LawText    # target=eflaw|law
  article_history(law_id, jo) -> list[dict]            # lawService lsJoHstInf
  old_and_new(mst) -> dict                             # oldAndNew
```

### 6.3 bills (M1)

```text
bills.sync(terms: range, *, incremental=True, progress=callback) -> SyncReport
bills.search(query, *, terms=None, date_from=None, date_to=None,
             top_n=20, status=None, proposer_kind=None) -> BillSearchResult
    BillSearchResult{rows: list[BillRow], period_note, elapsed_s, sources}
    BillRow{bill_no, name, proposer_display, propose_date, stage, plenary_date,
            summary, relevance, evidence: list[EvidenceSentence], link, alt_bill_no}
```

### 6.4 history (M2)

```text
history.trace(law_name, *, article=None, keyword=None, around=None, reverse=False) -> HistoryResult
    HistoryResult{coverage_note, timeline: list[TimelineEntry], moves: list[ArticleMove]}
    TimelineEntry{prom_date, prom_no, eff_date, rev_kind, bills: list[Bill],
                  changed_articles, diffs, explanation, explanation_evidence,
                  absorbed_bills: list[Bill], other_law_link: Field[str]}
```

### 6.5 foreign (M3)

```text
foreign.decompose(query) -> list[SubTopic]                 # LLM, 사용자가 화면에서 수정
foreign.search(subtopics, *, countries=DEFAULT, extra=None) -> ForeignResult
    ForeignResult{per_country: dict[country, CountryResult], summary_matrix, elapsed_s}
foreign.verify_numbers(original, translated) -> list[Warning]   # 코드 검사
```

---

## 7. 검색 엔진 설계 (`core.search`)

1. **청크 나누기**: 문서(의안 제안이유, 조문)를 문장 단위로 나눈 뒤(한국어: Kiwi 문장 분리, 국한문 혼용 포함) 3~5문장씩 묶어 청크를 만든다. 청크는 약 1000토큰 이하(snowflake-ko 학습 상한 고려).
2. **BM25**: 청크 텍스트를 Kiwi로 형태소 분석(명사·동사 어간·외국어·한자 유지)해 공백으로 이은 문자열을 FTS5에 넣는다. 질의도 같은 방식으로 토큰화한다. 법률 용어 사용자 사전(예: 비례대표, 투표관리관)을 둔다.
3. **벡터**: 청크 임베딩(sqlite-vec). 질의는 모델별 접두어 규칙(snowflake-ko는 `query: `)을 따른다.
4. **결합**: 문서 단위로 Reciprocal Rank Fusion(RRF, k=60)을 계산한다. 가중치는 평가셋으로 조정한다. 의안명 일치 가산점은 쓰지 않는다(법안명보다 내용 위주 요구).
5. **근거 문장**: 상위 문서의 문장들을 질의와 (a) 임베딩 유사도 (b) BM25 토큰 겹침으로 점수 매겨 상위 1~2문장을 원문 그대로 보인다. LLM이 쓴 문장은 근거로 쓰지 않는다.
6. **관련도 점수**: RRF 점수를 0~100으로 정규화해 표시하고, 문서 안에서 가장 가까운 청크의 코사인 유사도를 함께 기록한다.

---

## 8. LLM 사용과 예산 (월 US$20 상한)

### 8.1 용도별 기본 모델

| 용도 | 기본 모델 | 이유 |
|---|---|---|
| M1 의안 요약 | `claude-haiku-5-5` | 대량·저가 |
| M2 개정 내용 설명 | `claude-haiku-5-5` | 근거 병기, 짧은 출력 |
| M3 질의 분해 | `claude-haiku-5-5` | 짧은 출력 |
| M3 번역 | `claude-sonnet-5-5` | 법률 번역은 정확도 우선, 분량이 적어 예산 안 |

공급사 교체는 `lawscope.toml`의 `[llm] provider = "anthropic"|"openai"|"gemini"`로 하고, 공급사별 동급 모델 대응표를 둔다(OpenAI `gpt-6-luna`/`gpt-6.1-terra`, Gemini `gemini-3.1-flash-lite`/상위 모델 **[모델 ID 확정은 구현 시 공식 문서 재확인]**).

### 8.2 비용 추정 (추정, 한국어 1자 ≈ 1토큰으로 보수적으로 가정)

| 작업 | 1회 분량 | 월 4주 기준 비용 |
|---|---|---|
| M1 요약(검색 결과에 처음 나타난 의안만 생성·캐시) | 주제 3개 × 의안 50건 × (입력 1,500 + 출력 300토큰) | 약 $0.2 |
| M2 설명 | 주제 3개 × 회차 15건 × (3,000 + 800) | 약 $0.1 |
| M3 질의 분해 | 무시할 수준 | — |
| **데모(M1·M2) 합계** | | **약 $0.3** |
| (M3 추가 시) 번역(Sonnet) | 주제 3개 × 5개국 × 조문 12개 × (1,000 + 1,500) | 약 $13 |
| (M3 추가 시) 합계 | | 약 $13~14 |

- 11.8만 건 전체 요약을 미리 만들면 Haiku Batch로도 약 $18(추정) → 월 예산을 거의 다 씀. 그래서 **처음 화면에 나타날 때 생성하고 캐시**한다(B2: 질의와 무관한 요약이므로 캐시 재사용 가능).
- 번역 캐시는 조문 원문 해시 기준. 같은 조문은 다시 번역하지 않는다.
- 예산 장치: `llm_log`로 월 누적 추정 비용을 계산하고, 상한(기본 $20)의 80%에서 경고, 100%에서 호출 중단(요약·번역 칸은 "미확인(예산 초과)"로 표시). 상한은 설정으로 변경.

---

## 9. M1 bills 상세

- **수집**: 대수별 `TVBPMBILL11`(1000건 페이지) → `bills`. 제안이유는 `BPMBILLSUMMARY`를 의안당 1회(약 11.8만 회, 최초 1회. 호출 한도 단위가 **미확인**이므로 하루 상한을 설정으로 두고 이어받기 지원).
- **증분**: (a) 대수 22의 의안번호 내림차순으로 마지막 의안번호까지 (b) 계류 의안 재수집 후 비교 (c) 가결 후 공포번호가 빈 의안 재조회(api_notes §1.7).
- **진행 단계(현재 스탠스) 판정**: 원천 값을 그대로 쓰되 어느 필드에서 왔는지 `stage_basis`에 남긴다. 순서는 다음과 같다(api_notes §1.5의 불일치 때문에 `PROC_STAGE_CD`만 쓰지 않음).
  1. `PROC_RESULT_CD` 값이 있으면 그 값(원안가결/수정가결/부결/폐기/대안반영폐기/수정안반영폐기/임기만료폐기/철회)
  2. 없으면 법사위 필드(`LAW_PROC_DT`, `LAW_PRESENT_DT`, `LAW_SUBMIT_DT`) → "법사위 체계자구심사"
  3. 소위(`TVBPMCONFINFO`, 17대 이후) → "소위 심사"
  4. 소관위 필드(`CMT_PROC_DT`, `CMT_PRESENT_DT`, `COMMITTEE_DT`) → "소관위 회부/심사"
  5. 22대 계류 의안은 `PROC_STAGE_CD`를 함께 표시
  6. 판정 불가 → "미확인"
- **대안반영폐기 → 대안 의안번호**: 대안(위원장 제안 의안)마다 `BILL_ID_REF` 호출로 역인덱스(`bill_alt_links`) 구축. 13~16대처럼 연결 데이터가 없으면 "미확인". 같은 날짜·같은 법률명으로 추정해서 채우지 않는다.
- **기간 지정(B3)**: 대수와 날짜를 함께 주면 교집합. 대수만 주면 그 대수의 의안 전부(대수 값 기준), 날짜만 주면 제안일 기준. 교집합이 비면 경고. 대수 경계는 임기 5/30~5/29 표 + API 교차검증.
- **발의자 표시**: 위원장 → "○○위원장(위원회 대안)", 정부 → "정부", 의원 → "대표발의자 외 N인"(N = 공동발의자 수, `BILLINFOPPSR` 또는 `PUBL_PROPOSER`). 13대 "외 279인"(찬성자)은 별도 표시.
- **의결날짜**: `PROC_DT`. 임기만료폐기는 임기 만료일이 들어가므로 "해당 없음(임기만료)"로 표시. 계류 중이면 "해당 없음".
- **필터**: 처리상태(`PROC_RESULT_CD` 값), 발의자 유형(`PROPOSER_KIND`).

---

## 10. M2 history 상세

1. `find_law` → 법령ID. 계보 매핑 테이블(`law_lineage`)로 선행법(예: 공직선거법 `001725` ← 국회의원선거법 `001724`, 연결 공포번호 04739)을 함께 대상에 넣는다. 매핑은 "타법폐지 공포번호 = 후속법 제정 공포번호" 규칙으로 후보를 만들고, 사용자가 확인한 것만 저장한다.
2. `list_versions` → 연혁 전체(시행일 단위 행을 법령일련번호로 묶음).
3. 조항 지정 시 `article_history(ID, JO)`로 후보 회차를 고르고, 키워드 지정 시 전 회차의 조문을 받아(JO 없이 1회차당 1호출, 캐시) 키워드가 나타나거나 사라지는 회차를 찾는다.
4. 조문 비교: `<개정 …>` 주석과 공백을 정규화한 뒤 difflib로 글자 단위 diff. 신설·삭제·개정을 판정한다.
5. **이동·분리·통합**: (a) 법제처 `조문이동이전/이후` 필드 (b) 이전 회차 조문과 다음 회차 조문의 텍스트 유사도(임베딩 + 문자 n-gram)로 1:N(분리), N:1(통합) 후보를 만든다. 후보는 근거 점수와 함께 "후보"로 표시하고, 확정하지 않는다.
6. **의안 매칭**: 법제처 `공포일자`·`공포번호` ↔ 국회 `PROM_DT`·`PROM_NO`(정규화 후 비교), 법률명으로 교차 확인. 매칭에 쓴 필드를 `match_basis`로 저장. 실패 시 "미확인".
7. 매칭된 의안이 대안이면 `bill_alt_links`로 대안반영폐기 의안 목록을 붙인다.
8. 타법개정: 해당 버전 본문의 `개정문내용` 첫 줄과 `부칙(법률명) <제N호,날짜>`를 파싱해 개정한 법률명을 얻고, 같은 공포번호로 국회 의안을 찾는다. 실패하면 "미확인".
9. 설명: 신구 조문 + 의안 제안이유를 근거로 LLM이 2~4문장 설명. 설명 옆에 근거 원문(조문 diff 부분, 제안이유 문장)을 병기. 번호·날짜는 설명에 넣지 않고 표의 원천 값을 쓴다.
10. 역추적 모드: 현행 조문에서 시작해 이전 회차로 거슬러 올라가며 같은 조문(이동 포함)을 따라간다.
11. 출력 상단에 수록 범위 표시: 예) "국회의원선거법 1948.12.23부터 수록, 그 이전 미수록".
- 인수 시나리오: `tests/scenarios/kongjik_tupyogu.yaml` — '투표구선거관리위원회' → '읍·면·동선거관리위원회'·'투표관리관' 분리. **기대값(공포일·의안번호)은 비워 두고**, 사용자가 도구 결과를 검토해 채운다.

---

## 11. M3 foreign 상세 — **후순위(E1)**

- M1·M2 데모가 확인된 뒤 별도 계획(`docs/PLAN_M3.md`)으로 작성해 승인받는다.
- 지금 단계에서는 (a) 해외 소스 조사 결과를 api_notes §3에 기록하고 (b) 구조만 열어 둔다: `collectors/foreign/`, `foreign/` 폴더와 `core.models.ForeignProvision`, `llm_client`의 `translate`·`decompose` 용도는 core 설계에 포함하되 구현은 M3 단계에서 한다.
- 그때 다룰 항목: 국가별 수집 방식, "유사 사례" 판정 기준, 조·항·호 번호 파싱, 번역 숫자·번호 검사, 5개국 병렬 처리.

---

## 12. 프라이버시·출처

- 첫 실행 시 고지: "번역·요약·질의 분해를 위해 공개 법령·의안 텍스트와 입력하신 질의문이 선택한 LLM 공급사로 전송됩니다. 업무 문서는 전송되지 않습니다." 동의 기록을 남긴다.
- 업로드한 파일(kordoc 변환)은 로컬 검색에만 쓰고 LLM으로 보내지 않는다(기본값). **[결정 필요: 업로드 파일 요약 허용 여부]**
- 모든 결과 화면·파일 하단에 출처: "출처: 법제처 국가법령정보센터(조회 YYYY-MM-DD HH:MM)", "출처: 국회 열린국회정보 OpenAPI(…)", 해외 소스별 출처·라이선스 문구.

---

## 13. 목표 시간 달성 전략

| 모듈 | 목표 | 질의 시점에 하는 일 | 미리 하는 일 |
|---|---|---|---|
| M1 | 5분 | 질의 임베딩 1회 + FTS/벡터 검색 + 근거 문장 + (캐시 없는) 요약 생성 병렬 | 의안·제안이유 수집, 인덱싱 |
| M2 | 5분 | 연혁·조문 조회(캐시 우선), diff, 매칭, 설명 생성 | 자주 쓰는 법 연혁 사전 수집 옵션 |
| M3 | 10분 | 질의 분해, 5개국 병렬 검색, 선택 조문 번역 | 국가별 법령 사전 수집·인덱싱, 번역 캐시 |

- `run_log`에 모듈별 소요 시간 기록, 10분 초과 시 실패 표시.

---

## 14. 마일스톤 (세부)

| # | 내용 | 완료 기준 |
|---|---|---|
| 1 | 문서 조사, PLAN·api_notes·SETUP_KEYS 초안 (코드 없음) | 이 문서 승인 |
| 2 | core: 저장소, http(캐시·재시도), 국회·법제처 수집기 골격, 검색 엔진, llm_client(3사·예산·로그), 키 관리, 출력. **임베딩 모델 비교 실험**, **휴대용 꾸러미 시험판으로 사무용 PC 점검** | 단위 테스트 통과, 모델 비교표, 시험판 점검 결과 보고 |
| 3 | M1: 수집(13~22대), 하이브리드 검색, 표 출력, 대수·날짜 구간, 웹 화면(검색·표) | 평가 질의로 시간 측정, 정답 CSV가 있으면 적중 수 보고 |
| 4 | M2: 연혁 수집, 조항 추적, 신구대비, 의안 매칭, 대안반영폐기, 타법개정, 계보 매핑, 웹 화면 | 투표구선관위 시나리오 결과를 사용자 검토용으로 제출 |
| 5 | **데모 정리**: setup 화면/명령, 휴대용 꾸러미(M1·M2), 배포 안내(SETUP_KEYS 확정), M1·M2 평가 스크립트 | 동료 PC에서 꾸러미 실행, `lawscope eval run`(M1·M2) 결과 표 |
| 6 | (후순위) M3: PLAN_M3 승인 → 5개국 수집기, 질의 분해, 번역 병기, 번호 검증, 확장 국가 규칙 | 5개국 결과 + 요약 표, 10분 이내 |

- 원래 문서는 웹 UI를 6단계에 두었으나, 동료용 화면이 핵심 요구(C6)이므로 **각 모듈 마일스톤에 그 모듈의 화면을 함께 만드는 것**으로 바꾼다. **[결정 필요]**
- 각 마일스톤 끝에 동작 상태로 커밋·push하고 테스트 결과를 보고한다.

---

### 14.1 마일스톤 3 결과 (2026-12-05)

- 수집: 법률안 118,532건(13~22대), 제안이유 111,572건 신규(원문 없음 662건), 대안 연결 26,017건, 색인 117,472건. 처음 전체 수집·색인 7,802초(약 2시간 10분).
- 예시 질의(개발 PC, CLI, 모델 로딩 포함, 요약 생략): "여성 비례대표후보 순번"(13~21대) 20건 10.6초, "선거운동"(2000-01-01~2020-12-31) 20건 10.2초. 요약 포함(Gemini flash-lite, 상위 5건) 14.8초. 목표(5분) 이내.
- 정답 CSV는 아직 없음 → 적중 수는 미측정. `eval/answers/`에 넣으면 `lawscope eval run`으로 보고.
- 웹 화면: 검색·표·내보내기(CSV/MD/DOCX/HTML)·설정(키, LLM 고지, 제공자). 실행 파일 `LawScope_실행.bat`.

### 14.2 마일스톤 4 결과 (2026-12-05)

- 명령: `lawscope history trace <법령명> [--article 제N조] [--keyword 낱말,…] [--around 연도] [--reverse] [--explain]`, 웹 화면 "개정 이력", `lawscope eval run`(M2 정답 비교)
- 구현 메모(PLAN과 달라진 점)
  - 회차 본문은 `target=law&MST=`(공포 기준)로 받는다. 시행일 기준(eflaw+efYd)은 변경이 다른 회차로 잡히는 문제가 있었다(api_notes §2.4.1)
  - 선행법 연결은 규칙(부칙 폐지 조항 + 타법폐지 공포번호 일치)으로 자동 연결하되 화면·출력에 "규칙으로 연결, 사용자 확인 전"과 근거를 표시한다. 사용자가 확인한 연결은 `data/lineage_confirmed.toml`에 두고 "사용자 확인됨"으로 표시
  - 15대 등 국회 데이터에 공포번호가 없는 의안은 법률명·의결일로 "후보"만 제시하고 확정하지 않는다
  - 띄어쓰기만 다르거나 한자 호환 문자만 다른 경우는 변경으로 보지 않는다(NFKC + 공백 제거 비교)
  - 키워드 모드는 "바뀐 표현"(어절 단위로 키워드가 무엇으로 바뀌었는지)과 "키워드 등장 횟수 변화"를 함께 보여 준다
- 검증용 시나리오(투표구선거관리위원회 → 읍·면·동선거관리위원회·투표관리관): 도구 결과 **2005-08-04 법률 제7681호(일부개정), 가결 의안 172169 공직선거및선거부정방지법 일부개정법률안(정치개혁특별위원장 제안)**. 이 회차에서 키워드가 57회 → 0회, 바뀐 표현은 '투표구선거관리위원회가'→'읍ㆍ면ㆍ동선거관리위원회가'(5곳), '투표구선거관리위원회위원장ㆍ위원'→'투표관리관'(4곳) 등. 이 의안은 위원회가 직접 제안한 위원회안이라 대안반영폐기 의안 기록은 없음. **2026-12-05 사용자 확인: 정확함 → 기대값 입력, 인수 테스트 통과.** 선행법 4개 연결도 사용자 확인(`src/lawscope/data/lineage_confirmed.toml`)
- 소요 시간(개발 PC): 공직선거법 키워드 모드 처음 51초(선행법 4개 포함 131회차 본문 수집), 이후 17초. 조항 모드 3~12초, 연혁 전체 9초. 목표 5분 이내
- 의안 연결: 공직선거법 105회차 중 100회차 확정, 5회차는 국회 데이터에 공포번호가 없어 후보(api_notes §2.8)

### 14.3 마일스톤 5 결과 (2026-12-05, 진행 중)

- 결정(사용자): 수집 데이터를 꾸러미에 포함, 키는 각자 발급(보안 정책 문서화), 우선 3명에게 배포 후 피드백, Windows 다수·Mac 소수
- 꾸러미: `dist/LawScope_Windows.zip` 1.07GB(풀면 2.5GB), `dist/LawScope_Mac.tar.gz` 1.09GB. 내장 Python 3.13 + 의존 패키지 73개(휠, 버전 고정) + DB 1.62GB(공개 자료만) + ONNX 질의 인코더
  - `kiwipiepy_model`은 원본이 sdist뿐이라 빌드 때 휠로 만들어 넣음
  - Mac `onnxruntime` 1.32 휠은 macOS 14 이상 필요
  - DB 정리: llm_log·run_log·http_cache·LLM 고지 확인 기록 삭제, 무결성 검사, 파일 전체에서 키 값 바이트 검사(발견 시 빌드 중단)
- 추가 기능: 설정 화면 "연결 확인"(국회·법제처 실호출), "새 의안 받기"(백그라운드, 진행 표시), 도움말(사용 안내·키 발급·보안 정책), 키체인 사용 불가 PC는 `.env`로 저장, 이미 실행 중이면 브라우저만 엶, 법제처 연결 실패 시 저장된 법령 자료로 이력 표시
- Windows 꾸러미 시험(개발 PC, 한글·공백 포함 경로에 풀어서): 키 없이 의안 검색 5~6초(ONNX, CPU), 공직선거법 키워드 이력 18초(저장 자료 안내 표시), 키 넣은 뒤 연결 확인 정상, 새 법령(도로교통법 제44조) 이력 23초, 새 의안 받기 44초, Gemini 요약 정상
- Mac 꾸러미: 개발 PC에서 실행 시험 불가 → 사용자 Mac에서 확인 필요(특히 SQLite 확장 불러오기)
- 미확인: 사무실 PC(일반 사무용) 실행, 사무실 공인 IP 하나로 법제처 등록이 되는지

## 15. 테스트 계획

| 종류 | 위치 | 내용 | 네트워크 |
|---|---|---|---|
| 단위 | `tests/unit/` | 정규화(날짜·공포번호·`<개정>` 주석), 단계 판정 규칙, 기간 교집합, diff·이동 후보, 번호 검사, 예산 계산, import 규칙 | 없음 |
| 수집기 계약 | `tests/integration/` | 녹화한 실제 응답(`tests/fixtures/`, 키 제거)으로 파서 검증. 단건 객체/배열 혼재, 필드 누락 케이스 포함 | 없음 |
| 실호출 | `tests/integration/ -m live` | 실제 API 소량 호출(필드명 변경 감지). 키가 없으면 건너뜀 | 있음(선택) |
| 인수 | `tests/scenarios/` | 투표구선관위 시나리오 등. 기대값 비어 있으면 "검토 대기"로 표시하고 실패시키지 않음 | 있음 |
| 평가 | `eval/` | 사용자 정답 파일 대비 M1 적중/오답, M2 일치 건수, M3 발견율·번호 일치율, 시간 | 있음 |

- 정답 파일 형식은 마일스톤 6 전에 `eval/README.md`로 정의(초안은 마일스톤 3에서 M1부터).

---

## 16. 위험과 대응

| 위험 | 대응 |
|---|---|
| 국회 API 호출 한도 단위 미확인 → 11.8만 건 제안이유 수집 중 차단 | 하루 상한 설정, 이어받기, `ERROR-337` 감지 시 자동 중단 |
| 법제처 IP 등록 | 꾸러미 시험판으로 조기 확인, SETUP_KEYS에 등록 절차 안내 |
| 사무용 PC에서 임베딩이 느림 | ONNX int8, 질의만 인코딩, 측정 후 경량 모델 대안 |
| 사내 보안 정책이 실행 차단 | 시험판으로 조기 확인, 안 되면 ② 재검토 |
| API 필드 변경 | 실호출 계약 테스트, pydantic 검증 실패 시 "오류" 표시 |
| 13~16대 대안 관계 없음 | "미확인" 표시, 추정 금지 |

---

## 17. 승인 요청 목록

1. 기술 선택(§2) — 특히 FastAPI+htmx 웹 UI, SQLite FTS5+sqlite-vec
2. 임베딩 모델 운영 방식(§2.1) — 한국어 snowflake-ko, 마일스톤 2에서 비교 후 확정
3. 배포 방식 ③ 휴대용 꾸러미 권장(§3)과 배포 파일 공유 경로
4. LLM 용도별 모델과 예산 장치(§8)
5. 요약은 처음 표시될 때 생성·캐시(§8.2)
6. 웹 화면을 모듈 마일스톤마다 함께 구현(§14)
7. 업로드 파일의 LLM 전송 기본 금지(§12)
8. M3를 M1·M2 데모 이후로 미루는 마일스톤 재배치(§14) — 사용자 요청(E1) 반영
