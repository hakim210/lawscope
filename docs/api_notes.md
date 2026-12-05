# API 조사 노트 (api_notes.md)

- 조사일: **2026-12-05** (별도 표기가 없으면 모든 항목 공통)
- 검증 표기
  - **[doc]** 공식 문서(명세서·가이드·약관)에서 확인
  - **[live]** 실제 호출 응답에서 확인 (국회 키·법제처 OC로 호출)
  - **[repo]** GitHub 저장소 소스·README에서 확인 (2차 근거)
  - **미확인** 확인하지 못함. 값을 추정해서 채우지 않음
- 이 문서의 필드명은 모두 공식 문서 또는 실제 응답에서 옮긴 것이다. 기억으로 쓴 필드명은 없다.
- 인증키 값은 이 문서에 쓰지 않는다(`.env`에만 있음).

---

## 1. 국회 열린국회정보 Open API (open.assembly.go.kr)

### 1.1 공통

| 항목 | 내용 | 근거 |
|---|---|---|
| 요청 형식 | `https://open.assembly.go.kr/portal/openapi/<서비스코드>?KEY=<키>&Type=json&pIndex=1&pSize=100&<요청인자>` | [doc][live] |
| 기본 인자 | `KEY`(필수), `Type`(xml/json, 생략하면 xml), `pIndex`(기본 1), `pSize`(기본 100, **최대 1000**) | [doc][live] |
| **User-Agent** | curl 기본 UA로 호출하면 `HTTP 400 "Bad Request."`. 브라우저형 UA(`Mozilla/5.0 …`)를 넣으면 정상. 공식 문서에는 없는 내용 | [live] |
| JSON 구조 | `{"<SVC>":[{"head":[{"list_total_count":N},{"RESULT":{"CODE":"INFO-000",…}}]},{"row":[…]}]}`. 데이터가 없으면 최상위에 `{"RESULT":{"CODE":"INFO-200",…}}` | [live] |
| **모르는 인자는 무시** | 명세서에 없는 요청인자는 오류 없이 무시되고 전체가 반환됨. 필터가 적용됐는지 `list_total_count`로 반드시 확인 | [live] |
| 정렬 | 정렬 인자 없음. 실제로는 의안번호 내림차순으로 반환됨. 보장 여부 **미확인** | [live] |
| 호출 한도 | 명세서마다 "요청제한횟수 200000". 단위(일/월, 키별/서비스별) **미확인**. 오류코드 337 설명이 "일별 트래픽 제한" | [doc] |
| 초당 제한 | 문서에 없음, **미확인**. 연속 약 150회 호출에서 제한 없음 | [live] |
| 오류코드 | `INFO-000` 정상, `INFO-200` 데이터 없음, `INFO-300` 키 사용 제한, `ERROR-300` 필수값 누락, `ERROR-290` 잘못된 키, `ERROR-310` 서비스 없음, `ERROR-333` 요청위치 타입 오류, `ERROR-336` 1000건 초과, `ERROR-337` 일별 트래픽 초과, `ERROR-500` 서버 오류, `ERROR-990` 키 폐기 | [doc][live 일부] |
| 서비스 카탈로그 | `OPENSRVAPI` (281개 서비스). `DDC_URL` = 명세서 xlsx 주소 `https://open.assembly.go.kr/portal/data/openapi/downloadOpenApiSpec.do?infId=<INF_ID>&infSeq=2` (일부는 `infSeq=1`) | [live] |
| 대수 표기 | 서비스마다 다름: `AGE='22'` 또는 `ERACO='제22대'` | [doc][live] |
| robots.txt | open.assembly.go.kr: `/admin/`만 금지 | [live] |

### 1.2 사용할 서비스

| 서비스코드 | 이름 | 용도 | 필수 인자 | 근거 |
|---|---|---|---|---|
| `TVBPMBILL11` | 법률안 심사 및 처리(의안검색) | **법률안 목록 핵심**. 의원·정부·위원장 발의, 계류·처리 모두 | `AGE` | doc+live |
| `ALLBILLV2` | 의안정보 통합 API | 대수 단위 일괄 수집, 공포·진행단계·원문 URL | `ERACO` | doc+live |
| `ALLBILL` | 의안정보 통합 API(단건) | 의안번호로 조회 | `BILL_NO` | doc+live |
| `BILLINFODETAIL` | 의안 상세정보 | 공포일·공포번호 | `BILL_ID` | doc+live |
| `BILLINFOPPSR` | 의안 제안자정보 | 대표·공동발의자 명단 | `BILL_ID` | doc+live |
| `BPMBILLSUMMARY` | 법률안 제안이유 및 주요내용 | **본문 텍스트** | `BILL_NO` | doc+live |
| `BILLRCPV2` | 의안 접수목록 | 의안원문·비용추계서 HWP/PDF URL | `BILL_ID` | doc+live |
| `BILLJUDGECONF` | 의안 위원회심사 회의정보 | 회의별 진행 | `BILL_ID` | doc+live |
| `BILLLWJUDGECONF` | 의안 법사위 회의정보 | 법사위 회의별 진행 | `BILL_ID` | doc |
| `TVBPMCONFINFO` | 소위 심사정보(법률안) | 소위 회부·상정·의결 | `AGE` | doc+live |
| `nzmimeepazxkubdpn` | 국회의원 발의법률안 | 공동발의자 이름(쉼표 구분) | `AGE` | doc+live |
| `nwbpacrgavhjryiph` | 본회의 처리안건_법률안 | 표결 수, 정부이송일, 공포일 | `AGE` | doc+live |
| `nokivirranikoinnk` | 역대 국회 선거일·의원정수·임기 | 대수 ↔ 기간 | 없음 | doc+live |
| `BILLSESSPROD` | 회기정보 | 회기 시작·종료일 | 없음 | doc+live |

명세서로만 확인하고 호출하지 않은 서비스: `nzpltgfqabtcpsmai`(처리의안), `nwbqublzajtcqpdae`(계류의안), `nayjnliqaexiioauy`(본회의부의안건), `nxjuyqnxadtotdrbw`(최근 본회의처리), `ndiwuqmpambgvnfsj`(위원회 계류), `ncocpgfiaoituanbr`(의안별 표결현황), `nojepdqqaweusdfbi`(의원별 표결), `BILLJUDGE`, `VCONFBILLLIST`/`VCONFBILLCONFLIST`(회의록), `nzivskufaliivfhpb`, `BILLCNTMAIN`(통계). 출력 필드는 명세서 기준이며 실제 응답은 **미확인**.

### 1.3 서비스별 필드

**`TVBPMBILL11`** [doc+live]
- 요청: `BILL_ID, BILL_NO, AGE(필수), BILL_NAME, PROPOSER, PROPOSER_KIND, CURR_COMMITTEE_ID, CURR_COMMITTEE, PROC_DT, PROC_RESULT_CD, BILL_ID_REF`
  - `BILL_NAME`은 부분 일치, `PROC_DT`는 정확히 같은 날짜만 일치 [live]
- 출력(명세서): `BILL_ID, BILL_NO, AGE, BILL_NAME, PROPOSER, PROPOSER_KIND, PROPOSE_DT, CURR_COMMITTEE_ID, CURR_COMMITTEE, COMMITTEE_DT, COMMITTEE_PROC_DT, LINK_URL, RST_PROPOSER, LAW_PROC_RESULT_CD, LAW_PROC_DT, LAW_PRESENT_DT, LAW_SUBMIT_DT, CMT_PROC_RESULT_CD, CMT_PROC_DT, CMT_PRESENT_DT, PROC_DT`
- **응답에만 있는 필드** [live]: `PROC_RESULT_CD`(본회의 심의결과), `PASS_GUBUN`(처리의안/계류의안), `RST_MONA_CD`
- `PROPOSER` 예: `"김윤환의원등 10인 외 279인"`(13대), `"김남희의원 등 12인"`, `"내무위원장"`. `RST_PROPOSER` = 대표발의자 [live]
- `BILL_ID`: 옛 의안은 숫자 6자리, 17대 이후 `PRC_…`/`ARC_…` [live]
- `BILL_NO`: 13대 6자리(`131436`), 19대 이후 7자리(`2223601`) [live]
- `LINK_URL`: `https://likms.assembly.go.kr/bill/billDetail.do?billId=<BILL_ID>` [live]
- **`BILL_ID_REF`(참조의안코드)** [live]: 대안의 `BILL_ID`를 넣으면 그 대안에 반영되어 폐기된 원안 목록이 나옴(22대 대안 1건 → 244건, 모두 `대안반영폐기`).
  - 동작 확인: 17대, 22대
  - 13~16대: 대수별 표본 2건 모두 데이터 없음 → 연결 데이터가 없는 것으로 보이나 확정은 아님
  - 18~21대: **미확인**
  - 원안 → 대안 방향 필드는 없음. 대안별로 호출해 역인덱스를 만들어야 함

**`ALLBILLV2`** [doc+live]
- 요청: `ERACO(필수), BILL_ID, BILL_NO, BILL_KND, BILL_NM, PPSR_KND, PPSL_DT, JRCMIT_NM, RGS_CONF_RSLT`. `PPSL_DT`는 앞부분 일치(`2026-12`), `BILL_KND=법률안` 필터 동작 [live]
- 출력(명세서): `ERACO, BILL_ID, BILL_NO, BILL_KND, BILL_NM, PPSR_KND, PPSR_NM, PPSL_SESS, PPSL_DT, JRCMIT_NM, JRCMIT_CMMT_DT, JRCMIT_PRSNT_DT, JRCMIT_PROC_DT, JRCMIT_PROC_RSLT, LAW_CMMT_DT, LAW_PRSNT_DT, LAW_PROC_DT, LAW_PROC_RSLT, RGS_PRSNT_DT, RGS_RSLN_DT, RGS_CONF_NM, RGS_CONF_RSLT, GVRN_TRSF_DT`
- 응답에만 있는 필드 [live]: `PROM_LAW_NM, PROM_DT, PROM_NO, LINK_URL, PASSGUBN, PROC_STAGE_CD, HWP_URL1, HWP_URL2, PDF_URL1, PDF_URL2`
  - `HWP_URL1`/`PDF_URL1`이 어떤 문서인지 **미확인**(`BILLRCPV2`의 `BOOK_HWPURL`과 bookId가 다름)
- **중복 행** [live]: 13대 4557행 중 고유 `BILL_ID` 1446개. 22대 법률안은 23044행 중 5개 중복. `BILL_ID`로 중복 제거 필수. 14~21대 중복 비율 **미확인**
- 13대는 `PROC_STAGE_CD`가 전부 null, `PROM_LAW_NM`에 깨진 값이 있음 [live]

**`BILLINFODETAIL` / `ALLBILL`** — 공포 정보 [doc+live]
- `BILLINFODETAIL` 출력: `BILL_ID, BILL_NO, BILL_NM, PPSR_KIND, PPSR, PPSL_DT, PPSL_SESS, JRCMIT_NM, JRCMIT_CMMT_DT, JRCMIT_PRSNT_DT, JRCMIT_PROC_DT, JRCMIT_PROC_RSLT, LAW_CMMT_DT, LAW_PRSNT_DT, LAW_PROC_DT, LAW_PROC_RSLT, RGS_PRSNT_DT, RGS_RSLN_DT, RGS_CONF_NM, RGS_CONF_RSLT, GVRN_TRSF_DT, PROM_LAW_NM, PROM_DT, PROM_NO`
- 예: 13대 `131436` → `PROM_DT "1991-12-31"`, `PROM_NO "4462"`, `PROM_LAW_NM "국회의원선거법"` [live]
- `ALLBILL`은 같은 행이 여러 번 반환됨(중복 제거 필요) [live]
- `nwbpacrgavhjryiph`에는 `ANNOUNCE_DT`(공포일), `CURR_TRANS_DT`(정부이송일)만 있고 **공포번호는 없음** [live]

**`BILLINFOPPSR`** — 제안자 [doc+live]
- 출력: `ERACO, BILL_ID, BILL_NO, BILL_NM, PPSL_DT, PPSR_KIND, PPSR_CN, PPSR_POLY_NM, PPSR_NM, PPSR_CH_NM, REP_DIV, PPSR_ROLE, NASS_CD`
- `PPSR_ROLE`: `발의자`/`찬성자`, `REP_DIV`: `대표발의`(13대 찬성자는 `대표`) [live]
- 공동발의자 수 = `PPSR_ROLE='발의자'` 행 수 − 1. 찬성자는 따로 셈
- 위원장 대안은 행이 없음(`INFO-200`) [live]
- 목록 단계 대안: `nzmimeepazxkubdpn`의 `PUBL_PROPOSER`(쉼표 구분 이름), `PUBL_MONA_CD` [live]

**`BPMBILLSUMMARY`** — 제안이유·주요내용 [doc+live]
- 요청: `BILL_NO`(필수, 단건). 출력: `BILL_NO, BILL_NAME, BILL_ID, SUMMARY, AGE`
- 13·14·15·16·17·19·20·21·22대 표본 10건 모두 텍스트 있음(204~4365자). 13~16대는 국한문 혼용 [live]
- 누락률 **미확인**(표본 10건)
- 일괄 조회 불가 → 법률안 약 11.8만 건이면 의안당 1회 호출
- API에 본문 검색 인자는 없음(의안명 부분 일치만) → 내용 검색은 자체 색인 필요 [doc]
- 데이터 갱신 주기: 카탈로그 `LOAD_NM` "매일" [live]

**`BILLRCPV2`** — 원문 파일 URL [doc+live]
- 출력: `ERACO, BILL_ID, BILL_NO, BILL_KIND, BILL_NM, PPSR_KIND, PPSL_DT, PROC_RSLT, LINK_URL, BOOK_HWPURL, COST_HWPURL, PPSR_NM, WTHD_DT, BOOK_PDFURL, COST_PDFURL`
- URL 형식: `https://likms.assembly.go.kr/filegate/servlet/FileGate?bookId=<id>&type=0`(HWP) / `type=1`(PDF). 13대에도 있음 [live]
- 실제로 파일이 내려받아지는지 **미확인**(아래 robots.txt 때문에 시험하지 않음)

**심사 경과**
- `BILLJUDGECONF` 출력: `ERACO, BILL_ID, BILL_NO, BILL_NM, PPSR, PPSL_DT, JRCMIT_CONF_NM, JRCMIT_CONF_DT, JRCMIT_CONF_RSLT`. `JRCMIT_CONF_RSLT` 실제 값: `상정, 축조심사, 의결, 제안설명, 검토보고, 소위심사보고, 찬반토론` [live]
- `BILLLWJUDGECONF` 출력: `… LWCMIT_CONF_NM, LWCMIT_CONF_DT, LWCMIT_CONF_RSLT` [doc]
- `TVBPMCONFINFO` 출력: `AGE, BILL_NO, BILL_ID, COMMITTEE_ID, COMMITTEE_NAME, SUB_COMMITTEE_NAME, PRESENT_SESSION, PRESENT_CHA, PROC_SESSION, PROC_CHA, SUBMIT_DT, PRESENT_DT, PROC_DT, PROC_RESULT_CD, ENROLL_TYPE, CONF_BIGO`. **17대부터 있음**(13·16대 0건). 일부 의안이 비어 있는 이유 **미확인** [live]

### 1.4 대수별 건수 (`TVBPMBILL11` 법률안, `list_total_count`) [live]

| 대수 | 12 | 13 | 14 | 15 | 16 | 17 | 18 | 19 | 20 | 21 | 22(진행 중) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 건수 | 378 | 938 | 902 | 1951 | 2507 | 7489 | 13913 | 17822 | 24141 | 25858 | 23011 |

- 13대 제안일 범위 1988-06-13 ~ 1991-12-16, 21대 2020-06-01 ~ 2024-05-29, 22대 2024-05-30 ~ [live]
- 13~22대 합계 약 11.8만 건

### 1.5 단계·결과 값 (13·21·22대 전수 집계) [live]

- `PROPOSER_KIND`: `의원`, `정부`, `위원장`
- `PROC_RESULT_CD`(본회의): `원안가결, 수정가결, 부결, 폐기, 대안반영폐기, 수정안반영폐기, 임기만료폐기, 철회`, 계류 중이면 null. 명세서 예시의 `회기불계속폐기`는 실제 데이터에 없음
- `CMT_PROC_RESULT_CD`(소관위): `원안가결, 수정가결, 대안가결, 위원회안가결, 번안가결, 대안반영폐기, 수정안반영폐기, 폐기, 철회, 심사미료, 회송`
- `LAW_PROC_RESULT_CD`(법사위): `원안가결, 수정가결, 심사미료`
- `ALLBILLV2.PROC_STAGE_CD`(22대): `접수, 소관위접수, 소관위상정, 소관위심사, 소관위의결, 체계자구, 체계자구상정, 체계자구심사, 체계자구의결, 본회의부의, 본회의부의안건, 본회의, 본회의수정안, 본회의의결, 본회의불부의, 정부이송, 공포, 재의요구, 재의요구의결, 대안반영폐기, 수정안반영폐기, 철회`
  - 공식 정의 **미확인**. `PASSGUBN`·`RGS_CONF_RSLT`와 어긋나는 경우가 있음(예: 본회의 결과가 대안반영폐기인 의안 4792건 중 이 값이 대안반영폐기인 것은 1053건)
  - `RGS_CONF_RSLT`의 부결 29건과 `TVBPMBILL11` 부결 3건이 다름. 원인 **미확인**
- 13대 `ALLBILLV2` 전체에는 `임기만료폐기`, `불허가`도 있음

### 1.6 대수 ↔ 기간

- `nokivirranikoinnk` 출력: `ERACO, GCL_ELEC_DIV, ELEC_DE, ASBLM_PSNUM, TERM_BG, TERM_ED, PROD, RMK` [doc+live]
  - 13~22대가 두 벌씩 중복, 날짜 형식이 제각각(`"2024. 5. 30."`, `"2012. 5.30"`)
  - **오류 있음**: 한 묶음의 제15대 `TERM_BG/TERM_ED`에 14대 값이 들어 있음, 제21대 `ELEC_DE`가 묶음마다 다름 [live]
  - 일관된 값: 각 대수 임기 5월 30일 ~ 4년 뒤 5월 29일
- `BILLSESSPROD` 출력: `ERACO, SESS, SESS_BG_DT, SESS_ED_DT` (예: `제22대, 제439회, 2026.09.01, 2026.12.09`) [live]
- 교차 근거: 21대 임기만료폐기 의안의 처리일 2024-05-29, 13대 1992-05-29 [live]

### 1.7 증분 수집

- **수정일 기준 필터 없음, 의안 단위 수정 시각 필드 없음** [doc+live]
- 대체 방법 [live]
  - 신규 의안: 의안번호 내림차순 응답을 마지막으로 받은 `BILL_NO`까지 넘기기, 또는 `ALLBILLV2` `PPSL_DT` 앞부분 일치
  - 처리된 의안: `TVBPMBILL11` `PROC_DT=YYYY-MM-DD`
  - 단계 변화: 계류 의안(22대 약 1.6만 건, 1000건씩 약 24회)을 주기적으로 다시 받아 비교
  - 공포: 가결 후 `PROM_NO`가 비어 있는 의안을 `BILLINFODETAIL`로 다시 조회

### 1.8 의안정보시스템(likms) 원문과 robots.txt

- `https://likms.assembly.go.kr/robots.txt` (2026-12-05) [live]:
  ```
  User-agent: *
  Disallow: /
  User-agent: Yeti
  Disallow: /
  Allow: /bill/
  …
  ```
  → 일반 크롤러는 **사이트 전체 금지**. `/bill/` 허용은 네이버 Yeti에만 해당
- 결론: likms의 상세 페이지와 원문 파일(`/filegate/`)은 **자동으로 일괄 수집하지 않는다.** 원문은 링크로만 보여주고, 본문 텍스트는 `BPMBILLSUMMARY` API를 쓴다. HWP/PDF 변환(kordoc)은 사용자가 직접 내려받은 파일을 넣을 때만 쓴다(§4 참고).
- 13~16대 대안 관계는 likms 상세 페이지에만 있을 수 있으나 robots.txt 때문에 확인하지 않음 → **미확인**

---

## 2. 법제처 국가법령정보 공동활용 Open API (open.law.go.kr)

### 2.1 공통

| 항목 | 내용 | 근거 |
|---|---|---|
| 목록 | `https://www.law.go.kr/DRF/lawSearch.do` | [doc][live] |
| 본문 | `https://www.law.go.kr/DRF/lawService.do` | [doc][live] |
| 필수 인자 | `OC`, `target`, `type` | [doc] |
| 페이징 | `display`(기본 20, 최대 100), `page` | [doc][live] |
| 조번호 `JO` | 6자리 = 조 4자리 + 가지 2자리 (`000900` = 제9조, `001002` = 제10조의2) | [doc][live] |
| OC 값 | 가이드는 "신청한 API 인증값". DRF 페이지 주석은 "사용자 이메일의 ID". 어느 쪽인지 **미확인** | [doc][live] |
| **IP/도메인 등록** | 미등록 OC로 호출하면 `{"result":"사용자 정보 검증에 실패하였습니다.","msg":"OPEN API 호출 시 사용자 검증을 위하여 정확한 서버장비의 IP주소 및 도메인주소를 등록해 주세요."}` → **호출하는 장비의 IP 또는 도메인 등록이 필요**. 지금 OC는 이 PC에서 정상 호출됨(IP가 등록된 것인지 제한이 없는 것인지 **미확인**) | [live] |
| 신청 절차 | 회원가입 → 활용 신청 → 담당자 승인(신청 후 1~2일 이내) | [doc] https://open.law.go.kr/LSO/information/guide.do |
| 호출 한도 | 수치 없음, **미확인**. "트래픽 초과로 시스템에 부하가 발생할 경우" 제한될 수 있다고만 명시 | [doc] |
| **출처 표기 의무** | 영리 목적을 포함해 자유 이용 가능. 단 **출처를 표기하지 않거나 다른 기관으로 표기하면 저작권법 위반 소지(형사처벌 가능)** 명시 → 화면·출력물에 "법제처 국가법령정보센터" 출처 표기 필수 | [doc] |
| 응답 특성 | 결과가 1건이면 배열이 아니라 **객체**로 옴. 버전마다 있는 필드가 다름 | [live] |
| 재시도 | korean-law-mcp 소스 주석: 연혁 페이징 중 간헐적 404 → 재시도 권장 | [repo] |
| 공식 가이드 | https://open.law.go.kr/LSO/openApi/guideList.do | [doc] |

### 2.2 목적별 target

| 목적 | 호출 | type | 근거 |
|---|---|---|---|
| 현행 법령 검색 | `lawSearch.do?target=law&query=` | HTML/XML/JSON | [doc][live] |
| **연혁 목록(권장)** | `lawSearch.do?target=eflaw&LID=<법령ID>&nw=1,2,3` | HTML/XML/JSON | [doc][live] |
| 연혁 목록(공식 명칭) | `lawSearch.do?target=lsHistory` | **HTML만**(JSON 요청해도 HTML) | [doc][live] |
| **과거 버전 본문** | `lawService.do?target=law&MST=` 또는 `target=eflaw&MST=&efYd=` | law: HTML/XML/JSON, eflaw: +MD | [doc][live] |
| **조문별 변경 이력** | `lawService.do?target=lsJoHstInf&ID=<법령ID>&JO=<6자리>` | XML/JSON | [doc][live] |
| 일자별 조문 개정 이력 | `lawSearch.do?target=lsJoHstInf&regDt=`(또는 `fromRegDt`/`toRegDt`) | XML/JSON | [doc] |
| 일자별 법령 변경이력 | `lawSearch.do?target=lsHstInf&regDt=` | HTML/XML/JSON | [doc] |
| **신구법 비교** | 목록 `lawSearch.do?target=oldAndNew`, 본문 `lawService.do?target=oldAndNew&MST=` | HTML/XML/JSON | [doc][live] |
| 3단 비교 | `thdCmp` | 세부 **미확인** | [doc] |

### 2.3 연혁 목록 — `target=eflaw` + `LID` [doc][live]

- 요청 인자: `OC, target=eflaw, type, search, query, nw(1 연혁/2 시행예정/3 현행), LID, display, page, sort(lasc/ldes/dasc/ddes/nasc/ndes/efasc/efdes), efYd, date, ancYd, ancNo, rrClsCd, nb, org, knd, gana, popYn`
- `rrClsCd`(제개정 구분 코드): `300201` 제정, `300202` 일부개정, `300203` 전부개정, `300204` 폐지, `300205` 폐지제정, `300206` 일괄개정, `300207` 일괄폐지, `300209` 타법개정, `300210` 타법폐지, `300208` 기타
- 응답 루트 `LawSearch` → `totalCnt, page, numOfRows, resultCode, resultMsg, target, section, 키워드, law[]`
- `law[]` 필드: `id, 법령일련번호(=MST), 현행연혁코드, 법령명한글, 법령약칭명, 법령ID, 공포일자, 공포번호, 제개정구분명, 소관부처코드, 소관부처명, 법령구분명, 공동부령정보, 시행일자, 자법타법여부, 법령상세링크`
- 공직선거법(법령ID `001725`): **117행**. 시행일 단위 행이라 고유 법령일련번호 105개. 일부개정 76, 타법개정 40, 제정 1
- `lsHistory`(HTML)는 법령명 부분 일치라 시행령까지 섞임 → 기계 처리에는 `eflaw`+`LID` 사용

### 2.4 과거 버전 본문 [doc][live]

- `target=law`: `OC, target, type, ID 또는 MST, LM, LD, LN, JO, LANG`
- `target=eflaw`: `OC, target, type(HTML/XML/JSON/MD), ID 또는 MST, efYd(MST로 조회 시 필수), JO, chrClsCd`
- `ID`만 주면 현행본, 과거 버전은 `MST`(=연혁 목록의 법령일련번호)
- **`JO`를 지정하면 그 조문만** 반환(`법령키, 기본정보, 조문`만 있고 부칙·개정문 없음) → 조문 추적 시 트래픽 절약
- JSON 구조(루트 `법령`)
  - `법령키`(법령ID+공포일자+공포번호)
  - `기본정보`: `법령ID, 법령명_한글, 법령명_한자, 법령명약칭, 공포일자, 공포번호, 시행일자, 제개정구분, 의결구분, 제안구분, 언어, 법종구분, 소관부처, 연락부서, 제명변경여부, 한글법령여부, 공포법령여부, 별표편집여부, 편장절관, 전화번호, 공동부령정보`
  - `조문.조문단위[]`: `조문키, 조문번호, 조문가지번호, 조문여부("전문"=편장절 제목/"조문"), 조문제목, 조문내용, 조문시행일자, 조문변경여부, 조문이동이전, 조문이동이후, 조문참고자료, 조문제개정유형, 조문제개정일자문자열, 항[]`
    - `항[]`: `항번호, 항내용, 항제개정유형, 항제개정일자문자열, 호[]`(`호번호, 호내용`, `목[]`: `목번호, 목내용`)
    - 1994년본에는 `조문제개정유형`·`조문가지번호`·`항제개정유형`이 없음 → 필드 존재를 가정하지 않음
    - 항 내용 끝에 `<개정 2006.2.21, 2016.1.6, …>` 주석이 붙음 → 비교 전에 정규화
    - `조문이동이전`/`조문이동이후` 필드가 있음 → 조문 이동 추적에 사용 가능(값 형식 **미확인**)
  - `부칙.부칙단위[]`: `부칙키, 부칙공포일자, 부칙공포번호, 부칙내용`(해당 버전까지 누적)
  - `개정문.개정문내용`, `제개정이유.제개정이유내용`, `별표.별표단위[]`

### 2.4.1 회차별 본문은 공포 기준으로 받는다 [live, 마일스톤 4]

- `target=eflaw&MST=&efYd=<시행일>`은 **그 시행일에 시행 중인 본문**이다. 먼저 공포되고 나중에 시행되는 개정이 있으면 다른 회차 본문에 섞여, 변경이 엉뚱한 회차로 잡힌다(예: 2010.1.25 일부개정의 '종교시설' 투표소 규정이 2009.7.31 타법개정 회차의 변경으로 보였음)
- `target=law&MST=`(공포 기준 본문)로 받으면 그 공포로 바뀐 내용이 그 회차에 정확히 들어간다 → 도구는 이 방식을 쓴다
- 본문 크기: 공직선거법 1회차 약 0.5~0.7MB(JSON), 응답 0.5초 안팎. 105회차 전체 받는 데 4병렬로 약 25초
- 옛 본문에는 원문 입력 오류로 보이는 글자가 있음(예: 2001년 회차 '투표구'가 '투첨구'·'역표구'로 적힌 곳) → 도구는 원문 그대로 비교·표시

### 2.5 조문 비교 [doc][live]

- **`lsJoHstInf`(lawService.do)**: 요청 `ID, JO, display, page`. 응답 루트 `LawService` → `law[]` → `조문정보{조문번호, 조문링크, 변경사유, 조문변경일}`, `법령정보{법령일련번호, 시행일자, 법령구분명, 소관부처명, 공포번호, 제개정구분명, 공포일자, 소관부처코드}`
  - 공직선거법 제9조: 12건(1994 제정 ~ 2026 타법개정). 타법개정 포함
  - 실제 텍스트 변경보다 많이 잡히는 것으로 보임(원인 **미확인**) → 후보 버전 선별에만 쓰고 변경 여부는 본문 diff로 확정
  - `조문링크`에 `OC=test`가 박혀 있음, 문서의 필드 타입 표기에 오기 있음 → 실제 응답 기준
- **`oldAndNew`**: 응답 루트 `OldAndNewService` → `구조문_기본정보`, `신조문_기본정보`, `구조문목록.조문[]{no, content}`, `신조문목록.조문[]{no, content}`
  - 과거 버전 `MST`로도 동작(1994·1995·2005·2026 버전 확인)
  - **직전 버전 대비 바뀐 조문만** 들어 있음. 변경 부분은 `<P>…</P>`, 바뀌지 않은 항은 "(현행과 같음)"/"(생 략)"
  - 임의의 두 버전 비교는 불가 → 본문 두 개를 받아 직접 diff

### 2.6 타법개정 출처 [live]

타법개정 버전 본문(`target=law&MST=`)에서:
- `기본정보.제개정구분` = "타법개정", `공포번호`/`공포일자` = **개정한 다른 법률의 공포번호·일자**
- `개정문.개정문내용` 첫 줄에 개정 법률명(예: "형사소송법 일부개정법률", "…제15조(다른 법률의 개정) … ⑤ 공직선거법 일부를 다음과 같이 개정한다.")
- `부칙.부칙단위[]` 중 해당 공포번호 항목의 첫 줄: `"부칙(형사소송법) <제21857호,2026.8.4>"`
- `제개정이유`에는 **개정한 쪽 법률**의 제개정이유가 들어 있음
- 개정한 법의 법령ID를 직접 주는 필드는 **미확인**. `target=eflaw&nb=<공포번호>` 역검색 가능 여부 **미확인**
- 타법개정 회차의 공포번호가 개정한 법률의 공포번호이므로, 국회 PROM_NO와 대조하면 **개정한 법률의 의안**이 그대로 연결된다(예: 공직선거법 2007.12.21 제8730호 ↔ 177922 형사소송법 일부개정법률안(대안)) [live]

### 2.7 연혁 범위 [live]

- 공직선거법(`001725`): 1994.3.16 공직선거및선거부정방지법 제정(법률 제4739호)부터 현재까지 전 버전. 2005년 제명 변경 후에도 같은 ID
- **1994년 이전도 있음**: 국회의원선거법(`001724`, 별도 ID)은 1948.12.23(제17호)부터 1994.3.16 타법폐지(제04739호 = 공직선거법 제정 공포번호)까지. 1948년 본문도 조회됨
  - 1948년 최초본이 "일부개정"으로 표시되고 그 이전은 없음(원인 **미확인**)
- **선행법 ↔ 후속법 연결은 API가 하지 않음**. 단서는 타법폐지 공포번호 = 후속법 제정 공포번호, 그리고 제개정이유 텍스트 → 도구에 계보 매핑 테이블 필요
- 대통령선거법(`001727`, 1980.12.31 제정~; 같은 이름의 `001726`도 있음)·지방의회의원선거법(`001102`, 1988.4.6~)·지방자치단체의장선거법(`001101`, 1990.12.31~) 모두 수록, 마지막 연혁은 1994.3.16 타법폐지(제04739호) [live, 마일스톤 4]
- **선행법 찾는 규칙(마일스톤 4 구현)**: 후속법 제정 회차 부칙의 "제2조 (폐지법률) 대통령선거법ㆍ국회의원선거법ㆍ지방의회의원선거법 및 지방자치단체의장선거법은 이를 폐지한다"에서 법률명을 뽑고, `lawSearch.do?target=eflaw&query=<법률명>&nw=1,2,3`로 폐지된 법률의 법령ID를 찾은 뒤(이름이 정확히 같은 것만), 그 법의 마지막 연혁이 '타법폐지'이고 공포번호가 후속법 제정 공포번호와 같은 것만 잇는다 [live]
- `ancNo`(공포번호) 인자는 eflaw·law 목록에서 **걸러지지 않음**(전체 170,089건/5,636건이 그대로 옴) → 공포번호 역검색에는 못 씀 [live, 2026-12-05]

### 2.8 국회 데이터와의 대조 키

- 국회: `PROM_DT`(예 `"1991-12-31"`), `PROM_NO`(예 `"4462"`) [live]
- 법제처: `공포일자`(예 `19940316`), `공포번호`(예 `04739`, 0 채움) [live]
- 형식이 다르므로 정규화(날짜, 공포번호 정수) 후 비교
- **표본 검증(마일스톤 4, 2026-12-05)**: 공직선거법 105회차 중 **100회차가 의안 1건과 정확히 일치**(타법개정 40회차 포함). 못 찾은 5회차(1997.1.13 제5262호, 1997.11.14 제5412호, 1998.2.6 제5508호, 1998.4.30 제5537호, 2000.2.16 제6265호)는 모두 15대 의안이며, **국회 ALLBILLV2에 공포일·공포번호가 비어 있음**(15대 가결 법률안 1,120건 중 257건이 비어 있음. 13대 36, 14대 33, 16대 7, 21대 14, 22대 66건) → 도구는 법률명 일치 + 의결일이 공포일 전 60일 이내인 가결 의안을 "후보"로만 표시

---

## 3. 해외 법령 소스 (M3용 — M3는 M1·M2 데모 이후로 미룸, PLAN §11)

- 조사일 2026-12-05. 구현 전에(M3 착수 시) 엔드포인트·한도·라이선스를 다시 확인한다.
- 표기: [live] 실제 요청으로 확인, [doc] 공식 문서, [2차] 비공식 자료, **미확인**

### 3.1 소스별 요약

| 소스 | 접근 방식 | 형식·스키마 | 키 | 한도 | 라이선스 | 구조 인코딩 |
|---|---|---|---|---|---|---|
| 미국 OLRC uscode.house.gov | 벌크 zip (예: `download/releasepoints/us/pl/119/149/xml_usc52@119-149.zip`, 전체 `xml_uscAll`) [live] | USLM 1.0 XML (`USLM-1.0.15.xsd`) | 불필요 | 명시 없음 | 퍼블릭 도메인(17 USC §105) | `<section identifier="/us/usc/t52/s30106">`, `<subsection>`, `<paragraph>`, `<num value=…>`. **헌법은 USC XML에 없음** |
| 미국 api.govinfo.gov | REST `/collections`, `/packages/{id}/summary`, `/granules`, `POST /search`(전문 검색) | JSON. USCODE 패키지는 htm/pdf/mods(XML 링크 없음) | api.data.gov 키(https://www.govinfo.gov/api-signup) | 문서마다 다름(키당 1,000/h 또는 36,000/h, **미확인**). DEMO_KEY 30/h·50/day | 퍼블릭 도메인 | granule = 섹션 |
| 영국 legislation.gov.uk | 문서 URI 뒤 `/data.xml`, `/data.akn`, `/data.feed`. 검색 `/search/data.feed?text=` [live] | CLML(`legislation.xsd`), Akoma Ntoso 3.0, Atom | 불필요 | 5분당 1,500회, robots Crawl-delay 5, User-Agent에 연락처 필요 | OGL v3.0 | CLML `P1`=section, `P2`=subsection. AKN `eId="section-1-1"`. 미반영 개정은 `UnappliedEffects`. 성문 헌법 없음 |
| 독일 gesetze-im-internet.de | 목록 `gii-toc.xml`(6,152건, 매일 갱신), 법령별 `/{약칭}/xml.zip` [live] | 자체 DTD `gii-norm.dtd` 1.01 | 불필요 | 명시 없음 | 명시 문구 없음(**미확인**) | `<norm>` 하나 = § 하나(`<enbez>§ 9</enbez>`). Absatz는 `(1)` 텍스트라 정규식 분리. 연방법·기본법만 |
| 독일 NeuRIS(시험 서비스) | REST `/v1/legislation?searchTerm=`, ELI 경로, `/v1/bulk-zip-links` | JSON-LD, LegalDocML.de 1.9(AKN 기반) | 불필요 | 600/min/IP | **미확인** | `akn:article`·`akn:paragraph` eId로 Absatz까지 구조화. 현행법만 |
| 프랑스 DILA LEGI 덤프 | https://echanges.dila.gouv.fr/OPENDATA/LEGI/ 전체본 약 1.2GB + 일별 증분 | XML(Légifrance DTD) | 불필요 | — | Licence Ouverte 2.0 | `LEGIARTI`의 `<NUM>`(예 L222-2-1), 상위 계층 `CONTEXTE/TM`, 버전 이력 포함. alinéa 태그 없음. 1958년 헌법 포함 여부 **미확인** |
| 프랑스 Légifrance API(PISTE) | `api.piste.gouv.fr/dila/legifrance/lf-engine-app/`(`/search`, `/consult/*`) | JSON | OAuth2 client_credentials(`oauth.piste.gouv.fr/api/oauth/token`) | 수치 **미확인**, 초과 시 429 | Licence Ouverte 2.0 + 이용약관 | LEGI와 같은 ID. 웹사이트는 Cloudflare로 자동 수집 불가 |
| 일본 e-Gov 法令API v2 | `/api/2/laws`, `/law_data/{id}`(예 `elm=MainProvision-Article_5`), `/keyword`(전문 검색), 벌크 다운로드 [live] | 法令標準XML / JSON(본문은 base64 XML) | 불필요 | 명시 없음 | 公共データ利用規約 1.0(CC BY 호환) | `<Article Num>`, `<Paragraph Num>`, `<Item Num>`. **헌법 포함**(`321CONSTITUTION`) |
| 일본 Japanese Law Translation | 법령별 txt/pdf/docx 다운로드(API **미확인**) | HTML class가 법령XML 요소명 | 불필요(세션 쿠키) | **미확인** | PDL1.0. 번역은 비공식 참고 | — |
| EU Cellar | SPARQL `publications.europa.eu/webapi/rdf/sparql`, REST `/resource/celex/{CELEX}`(Accept 헤더) | RDF, XHTML, notice XML | 불필요 | **미확인**(무거운 쿼리 타임아웃) | 2011/833/EU, 콘텐츠 CC BY 4.0[2차] | XHTML `id="art_1"`. 원본과 통합본 class 체계가 달라 파서 2개 |
| 캐나다 Justice Laws | `/eng/XML/{id}.xml`, 목록 `Legis.xml`, 벌크 GitHub `justicecanada/laws-lois-xml` | 자체 XML(`lims:`) | 불필요 | 명시 없음 | Reproduction of Federal Law Order, OGL-Canada | `<Section><Label>15</Label><Subsection><Label>(1)`. 연방만. 헌법 XML은 404 |
| 호주 Federal Register of Legislation | OData `api.prod.legislation.gov.au/v1/`(Titles, Versions, Documents, Search) | 메타 JSON, 본문 Word/PDF/EPUB(XML 없음) | 불필요 | Crawl-delay 10 | CC BY 4.0 | 구조화 XML 없음 → docx 파싱 필요 |
| 뉴질랜드 | `api.legislation.govt.nz/v0/works`(`search_field=content`), `/versions` | JSON + html/pdf/xml 링크 | **필요**(키 없이 401 [live]). 이메일 신청[2차] | 키당 10,000/day | **미확인** | XML 스키마 **미확인** |

### 3.2 자동 수집이 막힌 사이트
- Légifrance 웹(Cloudflare), EUR-Lex 웹·legislation.govt.nz 웹(AWS WAF)은 프로그램 요청에 챌린지를 건다 → **API·벌크만 사용**. 우회하지 않는다.
- NeuRIS는 robots.txt `Disallow: /`이나 API 사용은 공식 문서가 허용.

### 3.3 lexifina/global-law — https://github.com/lexifina/global-law [repo]
- 국가별 저장소를 묶은 메타 저장소(법령·판례 1,091개 corpus, 9개 관할 + 하위 관할). 조문별 Markdown, git commit 1개 = 시행일 1개
- 라이선스: 메타 저장소 CC0, 텍스트는 국가별 저장소 조건(예: 미국 본문 퍼블릭 도메인)
- 최신성: 자체 FRESHNESS.md 기준 국가법 405개 중 current 15개, stale 249개
- 번호가 텍스트 접두(`- (a)`)에만 있고 구조 태그 없음
- 판단: **1차 소스로 쓰지 않음**. 공식 소스 파싱 참고, 교차 검증 보조로만 사용

### 3.5 M3 착수 전 다시 확인 (2026-12-05) [live]

| 소스 | 확인 결과 |
|---|---|
| 일본 e-Gov v2 | `GET /api/2/keyword?keyword=選挙管理委員会 委員長&limit=3` → 200, total_count 248, 항목마다 `law_info.law_id`, `revision_info.law_title`, `sentences[].position`. `GET /api/2/law_data/325AC1000000100?law_full_text_format=xml` → 本文 XML(조문 418개, `Article Num="5_2"` = 第5条の2) |
| 영국 | `GET /search/data.feed?text=…&type=ukpga` → 200, Atom `<entry>` 20개. `/ukpga/2000/41/data.xml`(PPERA 2000) 6.4MB |
| 독일 | `gii-toc.xml` 6,152건(`bwahlg` 포함), `/gg/xml.zip` 56KB, `/bwahlg/xml.zip` 60KB. NeuRIS `GET /v1/legislation?searchTerm=Bundeswahlleiter&size=3` → 200, hydra Collection(totalItems 10) |
| 미국 | 다운로드 페이지가 `https://uscode.house.gov/download.html`로 이동(옛 `download/download.shtml`은 404). 타이틀 zip 예: `download/releasepoints/us/pl/119/149/xml_usc52@119-149.zip`(259KB). govinfo `POST /search?api_key=DEMO_KEY` → 200(데모 키 30회/시). 헌법: USC XML에 없음 → `archives.gov/founding-docs/constitution-transcript`(HTML) 200. `constitution.congress.gov`는 403(봇 차단) |
| 프랑스 | LEGI 덤프 `Freemium_legi_global_20261108-140000.tar.gz` + 일별 증분 30개. PISTE는 계정 필요(미시험) |
| 캐나다 | `/eng/XML/E-2.01.xml`(Canada Elections Act) 2.46MB, `<Section><Label>` 963개 |
| EU | `GET publications.europa.eu/resource/celex/32016R0679`, `Accept: application/xhtml+xml`, `Accept-Language: eng` → 200, XHTML 807KB |

**다국어 검색 실험**(snowflake-ko): 한국어 질의로 여러 언어 조문을 한꺼번에 검색하면 일본어 조문 쪽으로 치우친다. 나라별로 따로, 그 나라 말 검색어로 검색하면 정답 조문이 1위(캐나다 s.13 0.74, s.16 0.71 / 일본 第5条の2 0.69). → PLAN_M3 §2

### 3.4 미확인
- govinfo 키당 실제 한도, PISTE 쿼터
- 독일 GII·NeuRIS, 뉴질랜드 라이선스
- LEGI의 1958년 헌법 포함, 캐나다 헌법 XML 제공 여부
- 영국 연구용 벌크 접근 조건(접속 시 401)

---

## 4. 문서 변환 (HWP/PDF)

### 4.1 kordoc — https://github.com/chrisryugj/kordoc [repo]
- 확인 시점: HEAD `c9cf9a6`(2026-12-04), npm `kordoc` 4.25.41
- 입력: HWP 3.x·5.x, HWPX, HWPML 2.x, **PDF**, DOCX, XLSX, PPTX, 이미지
- 출력: Markdown, JSON(블록)
- 런타임: **Node.js ≥ 20** (TypeScript). PDF는 내장 wasm 엔진
- Python SDK: PyPI `kordoc` 0.2.1(MIT, Python ≥ 3.11). **Node.js와 kordoc 엔진을 따로 설치해야 함**
- CLI: `npx kordoc 문서.hwpx -o 문서.md`, `npx kordoc 문서.pdf --format json`
- 한계: 한컴 DRM 문서 불가(`DRM_PROTECTED`), 암호 문서는 `--password`. OCR은 범위 밖이므로 쓰지 않음
- 라이선스: **MIT**. Apache-2.0 파생 코드 포함 → 재배포 시 NOTICE 동봉
- 벤치마크 수치는 저자 자체 측정(독립 검증 **미확인**)

### 4.2 Python PDF 대안 (PyPI 확인) [doc]

| 패키지 | 버전 | 라이선스 |
|---|---|---|
| pypdf | 7.2.0 | BSD-3-Clause |
| pdfplumber | 0.11.11 | MIT |
| pypdfium2 | 5.15.2 | BSD-3-Clause / Apache-2.0 |
| pdfminer.six | 20260107 | MIT |
| pymupdf | 2.2 | **AGPL-3.0 또는 상용** → 사용하지 않음 |

- 한국어 PDF 추출 품질 **미확인**

### 4.3 이 프로젝트에서의 위치
- 의안 본문은 `BPMBILLSUMMARY` API 텍스트를 쓰므로 일괄 변환은 필요 없음
- likms 원문 자동 수집은 robots.txt로 금지(§1.8) → 변환은 **사용자가 직접 받은 파일을 올릴 때만** 사용

### 4.4 korean-law-mcp — https://github.com/chrisryugj/korean-law-mcp [repo]
- 확인 시점: HEAD `bd16153`(2026-12-03), npm 4.15.42, **MIT**
- TypeScript/Node ≥ 20.19. 법제처 API 42개를 감싼 MCP 서버 + CLI
- 감싼 target이 공식 문서·실제 호출과 일치(`eflaw`, `lsHistory` HTML 파싱, `lsJoHstInf`, `oldAndNew`, `thdCmp` 등) → 교차 검증 자료
- 차이: 이 저장소는 `lsJoHstInf`를 `lawSearch.do`(일자별)로 호출함
- 판단: Python 도구에서는 라이브러리로 쓰지 않고 **참고 자료**로 씀(재시도 정책, 분리시행 처리, lsHistory 파싱)

---

## 5. 임베딩·검색 구성요소

### 5.1 임베딩 모델 (Hugging Face 모델 카드 확인)

| 모델 | 크기 | 차원 | 최대 토큰 | 라이선스 | 언어 | 공식 ONNX |
|---|---|---|---|---|---|---|
| `dragonkue/snowflake-arctic-embed-l-v2.0-ko` | 567,754,752 | 1024 | 8192(학습 시 1300 cap) | Apache-2.0 | ko, en | 없음 |
| `nlpai-lab/KURE-v1` | 567,754,752 | 1024 | 8192 | MIT | ko, en | 없음 |
| `BAAI/bge-m3` | **미확인** | 1024 | 8192 | MIT | 100+ | 있음 |
| `intfloat/multilingual-e5-small` | 약 118M(추정) | 384 | 512 | MIT | 약 100 | 있음(qint8 118MB) |
| `Qwen/Qwen3-Embedding-0.6B` | 0.6B | 32~1024 | 32K | Apache-2.0 | 100+ | GGUF 공식 |
| `nlpai-lab/KURE-v2` | 154M | multi-vector | 8192 | Apache-2.0 | ko, en | **미확인** |

한국어 검색 성능 — ko-embedding-leaderboard v2 (https://github.com/OnAnd0n/ko-embedding-leaderboard, 법률 셋 LawIRKo 포함):

| 모델 | LawIRKo | 평균 |
|---|---|---|
| snowflake-arctic-embed-l-v2.0-ko | 76.38 | 82.14 |
| KURE-v1 | 73.22 | 80.76 |
| bge-m3 | 70.72 | 79.30 |
| Qwen3-Embedding-0.6B | 71.48 | 75.88 |

- 리더보드 갱신일 **미확인**. multilingual-e5-small은 표에 없음(카드의 Mr.TyDi 한국어 MRR@10 54.3)
- 독일어·프랑스어·일본어 교차언어 성능: snowflake-ko/KURE는 **미확인**, bge-m3 수치는 이미지라 **미확인** → 자체 샘플 검증 필요
- CPU 속도 실측 **미확인**

### 5.2 BM25·저장소 (PyPI·공식 문서 확인)
- **kiwipiepy**: Apache-2.0, Windows `cp39-abi3-win_amd64` 휠. **0.25.0·0.25.1은 yanked("critical bug") → 0.24.1 고정**. 사용자 사전 지원
- **SQLite FTS5**: 사용자 정의 토크나이저는 C API로만 등록 가능 → Kiwi로 형태소를 나눠 공백으로 이은 텍스트를 `unicode61` FTS5에 저장. `bm25()` 내장. Windows Python 3.13.5 번들 sqlite3(SQLite 3.45.3)에서 FTS5와 `trigram` 토크나이저 생성 확인 [live, 개발 PC]. 다른 Python 버전은 실행 시 점검
- **sqlite-vec** 0.1.9: MIT/Apache-2.0, win_amd64 휠. "pre-v1, expect breaking changes". ANN 인덱스 여부 **미확인**(브루트포스 KNN)
- 대안: LanceDB 0.42.1(한국어 FTS **미확인**), faiss-cpu 1.16.1

---

## 6. LLM 공급사

### 6.1 구독과 API

| 공급사 | 구독에 API 포함? | 근거 |
|---|---|---|
| Anthropic | **Pro 미포함**("Free, Pro, and Enterprise plans aren't eligible"). Max·Ultra·Team만 월 API 크레딧 | https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers |
| OpenAI | **Plus 미포함**("API usage is billed separately") | https://help.openai.com/en/articles/8156019 |
| Google | AI Pro 쿼터는 AI Studio 웹 전용. 단 월 **$10 Cloud 크레딧**을 유료 API 키에 사용 가능 | https://aistudio.google.com/docs/google-ai-plans |

→ Python 앱에서는 **API 키 + 종량제**. 사용자 결정: 월 약 **US$20** 상한(PLAN.md §8)

### 6.2 가격 (USD / 1M 토큰, 2026-12-05)

| 공급사 | 모델 ID | 입력 | 출력 | Batch | 무료 티어 |
|---|---|---|---|---|---|
| Anthropic | `claude-haiku-5-5` | $0.10 (≤100K 프롬프트) | $0.50 | 50% 할인 | 없음(최소 $5 충전) |
| Anthropic | `claude-sonnet-5-5` | $2 | $10 | 50% | 없음 |
| OpenAI | `gpt-6-luna` | $0.10 | $0.50 | **미확인** | Free 티어 실제 무료량 **미확인** |
| OpenAI | `gpt-5-nano` | $0.05 | $0.40 | $0.025 / $0.20 | 〃 |
| Google | `gemini-3.1-flash-lite` | $0.25 | $1.50 | 50% | 있음(무료 티어 데이터는 제품 개선에 사용됨) |
| Google | `gemini-3.5-flash-lite` | $0.30 | $2.50 | 50% | 있음 |

- 가격 페이지: https://platform.claude.com/docs/en/about-claude/pricing , https://developers.openai.com/api/docs/pricing , https://aistudio.google.com/docs/pricing
- Gemini 무료·Tier 1 분당 한도 수치 **미확인**
- 한국어 법률 번역 품질의 공급사별 비교 자료 **미확인** → 자체 표본 비교
- Python SDK: `anthropic`, `openai`, `google-genai`

---

## 7. 미확인 항목 모음

**국회**
1. 호출 한도 200000의 단위와 초당 제한
2. `PROC_STAGE_CD` 값의 공식 정의
3. `ALLBILLV2` `HWP_URL1/2`·`PDF_URL1/2`의 문서 종류
4. likms FileGate가 실제로 파일을 내려주는지
5. `BILL_ID_REF` 18~21대 커버리지, 13~16대에 정말 없는지
6. `BPMBILLSUMMARY` 누락률
7. 14~21대 `ALLBILLV2` 중복 비율
8. `TVBPMCONFINFO`가 일부 의안에서 비어 있는 이유
9. 응답 정렬 보장 여부
10. 호출하지 않은 서비스들의 실제 응답

**법제처**
11. 호출 한도 수치
12. OC가 이메일 ID인지 별도 발급값인지, 현재 OC의 IP 등록 상태
13. `thdCmp`, `lsHstInf`, 일자별 `lsJoHstInf` 실제 응답
14. 타법개정 법률의 법령ID 필드, `nb` 역검색
15. 다른 선행 선거법의 연혁 수록 범위
16. `lsJoHstInf` "조문변경"이 텍스트 변경보다 많은 원인
17. 국회 `PROM_NO`와 법제처 `공포번호`의 1:1 일치 여부

**기타**
18. 임베딩 모델의 독·불·일 교차언어 성능, CPU 속도
19. (확인됨: Python 3.13.5/SQLite 3.45.3에서 FTS5 동작) 3.11·3.12 번들의 FTS5 포함 여부
20. Gemini 분당 한도, OpenAI `gpt-6-luna` Batch 가격
