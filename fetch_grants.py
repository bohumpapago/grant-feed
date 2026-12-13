"""기업마당(bizinfo.go.kr) 지원사업 공고 피드 생성기.

- '접수중' 공고 목록 전체를 읽고, 상세 페이지(사업개요·신청방법·신청 사이트·문의처·해시태그·첨부)를 붙여
  data/grants.json 으로 저장한다.
- 이전 grants.json 이 있으면 이미 받은 공고의 상세는 재사용하고 새 공고만 상세를 받는다(사이트 부담 최소화).
- 공고 내용이 바뀌지 않았으면 파일을 다시 쓰지 않는다(불필요한 커밋 방지).

사용: python fetch_grants.py [--out data/grants.json] [--full-detail]
공식 API: 환경변수 BIZINFO_API_KEY 가 있으면 기업마당 정책정보 개방 API로 목록을 받고,
         없거나 실패하면 웹 목록 수집으로 자동 전환한다. 키는 코드·로그·결과 파일에 남기지 않는다.
필요 패키지: requests, beautifulsoup4
"""
import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = "https://www.bizinfo.go.kr"
LIST_URL = BASE + "/sii/siia/selectSIIA200View.do"      # /web/lay1/bbs/S1T122C128/AS/74/list.do 의 이동 주소
DETAIL_URL = BASE + "/sii/siia/selectSIIA200Detail.do"
API_URL = BASE + "/uss/rss/bizinfoApi.do"   # 정책정보 개방 > 지원사업정보 API
API_KEY = os.environ.get("BIZINFO_API_KEY", "").strip()   # GitHub Secrets 로만 주입
API_PAGE = 100
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36 grant-feed/1.0")
PAGE_ROWS = 15
KST = timezone(timedelta(hours=9))
SCHEMA_VERSION = 1

session = requests.Session()
session.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})


def get(url, params=None, tries=4):
    last = None
    for i in range(tries):
        try:
            r = session.get(url, params=params, timeout=30)
            r.raise_for_status()
            r.encoding = r.encoding or "utf-8"
            return r.text
        except Exception as e:
            last = e
            time.sleep(2 * (i + 1))
    raise last


def parse_period(text):
    dates = re.findall(r"(\d{4})[.\-/]\s*(\d{1,2})[.\-/]\s*(\d{1,2})", text or "")
    fmt = [f"{y}-{int(m):02d}-{int(d):02d}" for y, m, d in dates]
    start = fmt[0] if fmt else None
    end = fmt[1] if len(fmt) > 1 else None
    return start, end, 0 if end else 1


def parse_list(html):
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for tr in soup.select("table tbody tr"):
        td = tr.find_all("td")
        if len(td) < 8:
            continue
        a = td[2].find("a")
        if not a or "pblancId=" not in (a.get("href") or ""):
            continue
        pid = re.search(r"pblancId=(\w+)", a["href"]).group(1)
        period = td[3].get_text(" ", strip=True)
        start, end, always = parse_period(period)
        views = re.sub(r"\D", "", td[7].get_text(strip=True))
        out.append({
            "id": pid,
            "title": a.get_text(" ", strip=True),
            "field": td[1].get_text(" ", strip=True),
            "period_text": period,
            "start_date": start, "end_date": end, "always_open": always,
            "ministry": td[4].get_text(" ", strip=True),
            "agency": td[5].get_text(" ", strip=True),
            "reg_date": td[6].get_text(strip=True),
            "views": int(views) if views else 0,
            "url": f"{DETAIL_URL}?pblancId={pid}",
        })
    return out


def html_to_text(node):
    if node is None:
        return ""
    for br in node.find_all("br"):
        br.replace_with("\n")
    for blk in node.find_all(["p", "li", "div", "tr", "h1", "h2", "h3", "h4"]):
        blk.append("\n")
    text = node.get_text("").replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", l).strip() for l in text.split("\n")]
    out, blank = [], False
    for l in lines:
        if not l:
            if not blank and out:
                out.append("")
            blank = True
        else:
            out.append(l)
            blank = False
    return "\n".join(out).strip()


def parse_detail(html):
    soup = BeautifulSoup(html, "html.parser")
    view = soup.select_one(".view_cont")
    fields, apply_url = {}, ""
    if view:
        for li in view.select("ul > li"):
            st, tx = li.select_one(".s_title"), li.select_one(".txt")
            if not st or not tx:
                continue
            label = st.get_text(strip=True)
            if "사이트" in label:
                a = tx.find("a", href=re.compile(r"^https?://"))
                if a:
                    apply_url = a["href"].strip()
            fields[label] = html_to_text(tx)
    hashtags = list(dict.fromkeys(
        h.strip() for h in re.findall(r"tag_li_list\d+'><span>#([^<]+)</span>", html) if h.strip()))
    files = []
    for m in re.finditer(r"fileLoad\(([^)]*)\)", html):
        args = re.findall(r"'([^']*)'", m.group(1))
        if len(args) >= 2 and args[0].startswith("/"):
            path = re.sub(r"/{2,}", "/", "".join(args[:-1]))
            if re.search(r"\.\w{2,5}$", path):
                files.append({"name": args[-1], "url": BASE + path})
    for a in soup.select(".attached_file_list a[href]"):
        href = a.get("href") or ""
        if "fileDown" not in href and "download" not in href.lower():
            continue
        if "바로보기" in a.get_text(strip=True):
            continue
        li = a.find_parent("li")
        fn = li.select_one(".file_name") if li else None
        name = (fn.get_text(strip=True) if fn else "") or a.get_text(strip=True) or "첨부파일"
        if name in ("다운로드", "바로보기"):
            name = "첨부파일"
        # fileDown 링크는 시간 제한 토큰이 붙어 있어 저장하지 않음(이름만)
        if not any(f["name"] == name for f in files):
            files.append({"name": name, "url": ""})
    return {
        "overview": fields.get("사업개요", ""),
        "apply_method": fields.get("사업신청 방법", ""),
        "apply_url": apply_url,
        "contact": fields.get("문의처", ""),
        "hashtags": hashtags,
        "files": files,
    }


def _redact(text):
    """오류 메시지에 URL(키 포함)이 섞여도 키는 가린다."""
    text = str(text)
    return text.replace(API_KEY, "***") if API_KEY else text


def _pick(it, *names):
    for n in names:
        v = it.get(n)
        if v not in (None, ""):
            return str(v).strip()
    return ""


def api_rows():
    """공식 API로 '접수중' 공고 목록. 형식이 예상과 다르면 예외 → 웹 수집으로 전환."""
    rows, seen = [], set()
    for page in range(1, 200):
        try:
            r = session.get(API_URL, params={"crtfcKey": API_KEY, "dataType": "json",
                                             "pageUnit": API_PAGE, "pageIndex": page}, timeout=40)
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            raise RuntimeError(f"API 요청 실패: {type(e).__name__}: {_redact(e)}") from None
        if isinstance(data, dict) and data.get("reqErr"):
            raise RuntimeError(f"API 거부: {data['reqErr']}")
        raw = data.get("jsonArray", data) if isinstance(data, dict) else data
        items = raw.get("item", raw) if isinstance(raw, dict) else raw
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list):
            raise RuntimeError("API 응답 형식을 알 수 없습니다")
        fresh = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            url = _pick(it, "pblancUrl", "link")
            pid = _pick(it, "pblancId", "seq")
            m = re.search(r"pblancId=(\w+)", url)
            if m:
                pid = m.group(1)
            title = _pick(it, "pblancNm", "title")
            if not pid or not title or pid in seen:
                continue
            seen.add(pid)
            fresh += 1
            period = _pick(it, "reqstBeginEndDe", "reqstDt")
            start, end, always = parse_period(period)
            reg = _pick(it, "creatPnttm", "pubDate")[:10]
            rows.append({
                "id": pid, "title": title,
                "field": _pick(it, "pldirSportRealmLclasCodeNm", "lcategory"),
                "period_text": period, "start_date": start, "end_date": end, "always_open": always,
                "ministry": _pick(it, "jrsdInsttNm", "author"),
                "agency": _pick(it, "excInsttNm"),
                "reg_date": reg, "views": 0,
                "url": f"{DETAIL_URL}?pblancId={pid}",
            })
        print(f"api page {page}: {fresh} (total {len(rows)})", flush=True)
        if fresh == 0 or len(items) < API_PAGE:
            break
        time.sleep(0.2)
    if not rows:
        raise RuntimeError("API에서 공고를 하나도 받지 못했습니다")
    return rows


def web_rows():
    rows, seen = [], set()
    for page in range(1, 300):
        items = parse_list(get(LIST_URL, {"rows": PAGE_ROWS, "cpage": page, "schEndAt": "N"}))
        fresh = [r for r in items if r["id"] not in seen]
        if not fresh:
            break
        seen.update(r["id"] for r in fresh)
        rows.extend(fresh)
        print(f"list page {page}: {len(fresh)} (total {len(rows)})", flush=True)
        if len(items) < PAGE_ROWS:
            break
        time.sleep(0.2)
    return rows


def load_previous(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return {g["id"]: g for g in data.get("grants", [])}, data
    except Exception:
        return {}, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/grants.json")
    ap.add_argument("--full-detail", action="store_true", help="이전 데이터 무시하고 상세 전부 다시 받기")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    out = Path(args.out)
    prev, prev_doc = ({}, None) if args.full_detail else load_previous(out)

    # 1) 목록 전체: 공식 API 우선, 실패하면 웹 목록
    rows, list_source = [], "web"
    if API_KEY:
        try:
            rows, list_source = api_rows(), "api"
            # 웹 목록의 조회수는 API에 없을 수 있어 이전 값을 유지
            for r in rows:
                r["views"] = (prev.get(r["id"]) or {}).get("views", 0)
        except Exception as e:
            print(f"공식 API 실패 → 웹 목록 수집으로 전환: {_redact(e)}", file=sys.stderr)
            rows = []
    else:
        print("BIZINFO_API_KEY 없음 → 웹 목록 수집", flush=True)
    if not rows:
        rows, list_source = web_rows(), "web"
    if not rows:
        print("목록을 하나도 읽지 못했습니다 — 기존 파일 유지", file=sys.stderr)
        sys.exit(1)

    # 2) 상세 (새 공고만)
    need = [r for r in rows if not (prev.get(r["id"]) or {}).get("detail_ok")]
    print(f"detail: {len(need)} new / {len(rows)} total", flush=True)
    details = {}

    def job(r):
        try:
            d = parse_detail(get(DETAIL_URL, {"pblancId": r["id"]}))
            d["detail_ok"] = True
        except Exception as e:
            print(f"  detail fail {r['id']}: {e}", file=sys.stderr)
            d = {"detail_ok": False}
        details[r["id"]] = d
        time.sleep(0.15)

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        list(ex.map(job, need))

    grants = []
    detail_keys = ("overview", "apply_method", "apply_url", "contact", "hashtags", "files", "detail_ok")
    for r in rows:
        old = prev.get(r["id"]) or {}
        d = details.get(r["id"]) or {k: old.get(k) for k in detail_keys if k in old}
        g = {**r, **{k: d.get(k, "" if k not in ("hashtags", "files") else []) for k in detail_keys}}
        g["detail_ok"] = bool(d.get("detail_ok"))
        g["first_seen"] = old.get("first_seen") or datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
        grants.append(g)

    # 3) 내용이 같으면 그대로 둔다 (조회수 변동만으로는 다시 쓰지 않음)
    def signature(items):
        return json.dumps([{k: v for k, v in g.items() if k != "views"} for g in items],
                          ensure_ascii=False, sort_keys=True)

    if prev_doc and signature(prev_doc.get("grants", [])) == signature(grants):
        print("변경 없음 — 파일 유지")
        return

    doc = {
        "schema_version": SCHEMA_VERSION,
        "source": "기업마당 bizinfo.go.kr 지원사업 공고(접수중)",
        "list_source": list_source,   # api(정책정보 개방 API) / web(웹 목록)
        "updated_at": datetime.now(KST).isoformat(timespec="seconds"),
        "total": len(grants),
        "grants": grants,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    text = json.dumps(doc, ensure_ascii=False, indent=1)
    if API_KEY and API_KEY in text:      # 만에 하나라도 키가 결과물에 섞이면 저장하지 않음
        print("결과에 인증키가 포함되어 저장을 중단합니다", file=sys.stderr)
        sys.exit(1)
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(out)
    print(f"saved {out} · {len(grants)}건 · {doc['updated_at']}")


if __name__ == "__main__":
    main()
