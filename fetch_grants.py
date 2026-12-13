"""기업마당(bizinfo.go.kr) 지원사업 공고 피드 생성기.

- '접수중' 공고 목록 전체를 읽고, 상세 페이지(사업개요·신청방법·신청 사이트·문의처·해시태그·첨부)를 붙여
  data/grants.json 으로 저장한다.
- 이전 grants.json 이 있으면 이미 받은 공고의 상세는 재사용하고 새 공고만 상세를 받는다(사이트 부담 최소화).
- 공고 내용이 바뀌지 않았으면 파일을 다시 쓰지 않는다(불필요한 커밋 방지).

사용: python fetch_grants.py [--out data/grants.json] [--full-detail]
필요 패키지: requests, beautifulsoup4
"""
import argparse
import json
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

    # 1) 목록 전체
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
        "updated_at": datetime.now(KST).isoformat(timespec="seconds"),
        "total": len(grants),
        "grants": grants,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(out)
    print(f"saved {out} · {len(grants)}건 · {doc['updated_at']}")


if __name__ == "__main__":
    main()
