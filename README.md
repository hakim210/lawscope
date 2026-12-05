# LawScope — 의안·법령 통합 조사 도구

국회 의안을 **내용으로** 찾고(M1), 법 조항의 **개정 이력과 근거 의안**을 추적하는(M2) 도구입니다.
해외 법령 검색(M3)은 M1·M2 데모 이후에 추가합니다. 설계는 `docs/PLAN.md`, API 조사는 `docs/api_notes.md`를 보세요.

> 현재 상태: **마일스톤 6 (M3 해외 법령) 진행 중**. M1 의안 검색, M2 개정 이력은 데모 꾸러미로 배포 중입니다.

## 설치 (Windows, PowerShell, 개발용)

Python 3.11 이상이 필요합니다.

```powershell
git clone https://github.com/hakim210/lawscope.git
cd lawscope            # 이후 명령은 모두 이 폴더(프로젝트 루트)에서 실행
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"

# 임베딩 색인(GPU PC): CUDA용 PyTorch를 먼저 설치한 뒤 sentence-transformers
pip install torch --index-url https://download.pytorch.org/whl/cu128
pip install -e ".[embed]"
```

PowerShell에서 스크립트 실행이 막혀 `Activate.ps1`이 안 되면, 활성화 없이 `.\.venv\Scripts\python.exe -m lawscope.cli ...`로 실행할 수 있습니다.

## 키 설정

발급 절차는 `docs/SETUP_KEYS.md`에 있습니다.

```powershell
lawscope setup          # 누락된 키 점검·입력(기본: Windows 자격 증명 관리자에 저장)
lawscope setup --check  # 점검만
```

개발용으로는 프로젝트 폴더의 `.env`에 써도 됩니다(`.env.example` 참고). `.env`는 git에 올라가지 않습니다.

## 실행 환경 점검

```powershell
lawscope doctor
```

## 의안 검색 (M1)

**웹 화면**: 프로젝트 폴더의 `LawScope_실행.bat`을 더블클릭하면 브라우저가 열립니다(검은 창을 닫으면 종료).

```powershell
lawscope bills sync --term 13-22      # 의안 목록·제안이유 수집과 색인 (처음 약 2시간, 이후 변경분만)
lawscope bills status --watch         # 수집·색인 진행률
lawscope bills search "여성 비례대표후보 순번" --from-term 13 --to-term 21
lawscope bills search "선거운동" --from-date 2000-01-01 --to-date 2020-12-31 --format csv --out 결과.csv
lawscope index convert                # (int8 도입 전에 만든 색인만) 벡터를 int8로 바꿔 DB 크기 축소
lawscope eval run                     # eval/answers/의 정답과 비교 (eval/README.md)
```

LLM 요약을 쓰려면 처음 한 번 고지를 확인해야 합니다(웹 화면 **설정** 또는 `lawscope setup`).

## 개정 이력 (M2)

웹 화면의 **개정 이력** 탭, 또는:

```powershell
lawscope history trace 공직선거법                                   # 연혁 전체: 회차별 가결 의안
lawscope history trace 공직선거법 --article 제147조 --reverse        # 조항: 현행 조문에서 거꾸로 추적(이동 포함)
lawscope history trace 공직선거법 --keyword 투표구선거관리위원회      # 키워드: 등장·소멸·바뀐 표현, 선행법 포함
lawscope history trace 공직선거법 -k 사전투표 --around 2013 --explain --format docx --out 이력.docx
```

- 회차마다 공포일·공포번호·시행일·제개정 구분, 가결 의안(연결 근거 표시), 신구 조문 대비, 대안반영폐기 의안, 타법개정 연결을 보여 줍니다.
- 이동·분리·통합은 텍스트 유사도로 만든 **후보**입니다. 국회 데이터에 공포번호가 없는 회차는 의안을 **후보**로만 표시합니다.
- `--explain`은 LLM으로 회차별 변경 설명을 붙이고, 설명 옆에 원문 근거(조문 변경 부분, 제안이유 문장)를 함께 보여 줍니다.

## 해외 법령 (M3)

웹 화면의 **해외 법령** 탭, 또는:

```powershell
lawscope foreign search "선거관리기관의 장에 대한 규정: 자격, 선출 방식, 임기, 권한" --plan-only   # 질의 분해만 보기
lawscope foreign search "선거관리기관의 장에 대한 규정" --subtopics "자격;선출 방식;임기;권한" --format docx --out 해외.docx
lawscope foreign search "정당 국고보조금 배분 기준" --countries us,uk,de,fr,jp,ca --no-tier1
```

- 해외 법령은 **Lexifina global-law**(global-law.lexifina.com, 각국 공식 출처의 사본)에서 찾습니다. 키는 필요 없고, 외국어 검색어가 전송됩니다(`docs/SECURITY.md`).
- LLM이 질의를 하위 항목과 나라별 검색어로 나누고(화면에서 수정 가능), 나라별로 조문을 찾아 고른 뒤 한국어로 번역합니다. 번역문의 숫자가 원문과 다르면 경고합니다.
- 결과 끝에 국가 × 하위 항목 요약 표(조문 번호 / 없음 / 오류)가 붙습니다.

## 데모 꾸러미 만들기 (배포 담당자용)

동료용 안내는 `docs/사용안내.md`, 키 발급은 `docs/SETUP_KEYS.md`, 보안 정책은 `docs/SECURITY.md`입니다(꾸러미의 웹 화면 '도움말'에도 들어 있음).

```powershell
# 1) 의존 패키지 버전 고정 목록 (torch·sentence-transformers 등 개발용 제외)
.\.venv\Scripts\python -m pip freeze --exclude-editable | Select-String -NotMatch '^(torch|sentence-transformers|transformers|nvidia|triton|huggingface|safetensors|scipy|scikit|pytest|respx|pyyaml|iniconfig|pluggy|sympy|mpmath|networkx|joblib|threadpoolctl|regex|tqdm|fsspec|filelock|setuptools)' | Out-File -Encoding utf8 dist\_build\constraints.txt
# 2) 꾸러미 (DB는 개인 기록·키를 지우고 키 값 검사를 통과해야 포함됨)
.\.venv\Scripts\python tools\build_bundle.py --target win   # dist\LawScope_Windows.zip
.\.venv\Scripts\python tools\build_bundle.py --target mac   # dist\LawScope_Mac.tar.gz (Apple Silicon, macOS 14+)
```

## 시연 영상 만들기

```powershell
pip install -e ".[demo]"                                   # playwright, imageio-ffmpeg (개발용)
$env:PLAYWRIGHT_BROWSERS_PATH="dist\_build\ms-playwright"; python -m playwright install ffmpeg   # 녹화용 인코더(0.1MB)를 프로젝트 안에
python tools\demo_video.py                                 # → dist\LawScope_데모.mp4 (약 4분 30초, 자막)
```

실제 웹 화면을 Chrome으로 자동 조작해 녹화합니다. 먼저 같은 장면을 한 번 돌려 결과를 저장해 두므로 녹화 때는 대부분 바로 나오고, 남는 대기 구간은 빨리 감기와 자막으로 표시합니다. 설정 화면의 키 값은 흐리게 가립니다.

## 테스트

```powershell
python -m pytest                         # 오프라인 테스트(녹화한 실제 응답 사용)
$env:LAWSCOPE_LIVE="1"; python -m pytest tests/integration/test_live_contract.py   # 실제 API 소량 호출
```

## 폴더

| 폴더 | 내용 |
|---|---|
| `src/lawscope/core` | 저장소, HTTP 캐시·재시도, 검색 엔진, LLM 클라이언트, 키 관리, 출력 |
| `src/lawscope/collectors` | 국회(`assembly.py`)·법제처(`moleg.py`) 수집기 |
| `src/lawscope/bills`, `history`, `foreign` | M1·M2·M3 (서로 직접 import 금지) |
| `data/` | DB, API 원본 캐시 (git 제외) |
| `logs/` | LLM 전송 기록, 실행 시간 기록 (git 제외) |
| `eval/` | 평가 스크립트와 결과 |

## 출처 표기

- 법령 정보: 법제처 국가법령정보센터 (출처 표기 의무)
- 의안 정보: 국회 열린국회정보 OpenAPI
