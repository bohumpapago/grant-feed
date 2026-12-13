# grant-feed

기업마당(bizinfo.go.kr)의 '접수중' 정부지원사업 공고를 매일 모아 하나의 JSON으로 제공하는 무료 피드입니다.

- 피드 주소: https://raw.githubusercontent.com/bohumpapago/grant-feed/main/data/grants.json
- 갱신: 매일 한국시간 오전 7시 (GitHub Actions `update-grants`), Actions 탭에서 수동 실행 가능
- 내용이 바뀐 날만 커밋됩니다.

## 형식
```json
{
  "schema_version": 1,
  "source": "기업마당 bizinfo.go.kr 지원사업 공고(접수중)",
  "updated_at": "2026-12-14T07:03:12+09:00",
  "total": 1056,
  "grants": [
    {
      "id": "PBLN_000000000128359", "title": "…", "field": "기술",
      "period_text": "2026-12-11 ~ 2027-01-21", "start_date": "2026-12-11", "end_date": "2027-01-21", "always_open": 0,
      "ministry": "중소벤처기업부", "agency": "…", "reg_date": "2026-12-11", "views": 9803,
      "url": "https://www.bizinfo.go.kr/sii/siia/selectSIIA200Detail.do?pblancId=…",
      "overview": "사업개요 본문", "apply_method": "…", "apply_url": "…", "contact": "…",
      "hashtags": ["…"], "files": [{"name": "…pdf", "url": "직접 링크 또는 빈 값"}],
      "detail_ok": true, "first_seen": "2026-12-13 23:20:49"
    }
  ]
}
```
`always_open: 1` 은 '예산 소진시까지 / 상시 접수' 등 마감일이 없는 공고입니다. 첨부파일 중 다운로드 토큰이 필요한 파일은 이름만 있고 `url`이 비어 있으니 원문(`url`)에서 받으세요.

## 수집 방식
1. **공식 API 우선**: 저장소 Secret `BIZINFO_API_KEY`(기업마당 정책정보 개방 > 지원사업정보 API 인증키)가 있으면 공식 API로 목록을 받습니다. `list_source`가 `"api"`로 표시됩니다.
2. **웹 목록(백업)**: 키가 없거나 API가 실패하면 기업마당 웹 목록을 읽습니다(`"web"`).
3. 사업개요·신청방법 등 상세는 두 경우 모두 새 공고만 상세 페이지에서 보충합니다.

인증키는 코드에 없습니다. Actions 실행 시 Secret으로만 들어가고, 오류 메시지에서도 가려지며, 결과 파일에 섞이면 저장을 중단합니다.

## 직접 실행
```bash
pip install -r requirements.txt
python fetch_grants.py            # 새 공고만 상세 수집
python fetch_grants.py --full-detail
```

공고의 저작권과 정확한 내용은 기업마당 및 각 소관기관에 있습니다. 신청 전 반드시 원문을 확인하세요.
