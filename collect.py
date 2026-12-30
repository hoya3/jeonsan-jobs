"""잡알리오 오픈API로 진행 중인 전산직 공고를 모으고, 마감된 공고의 경쟁률을 채운다.

사용법: uv run python collect.py
인증키는 환경변수 ALIO_API_KEY나 .streamlit/secrets.toml에서 읽는다.
"""

import csv
import json
import os
import re
import tomllib
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fill_units import (
    IT_PATTERN,
    LIMITED,
    LIMITED_PATTERN,
    NOT_IT_PATTERN,
    OUTPUT as BASE,
    UNCONFIRMED,
    fetch,
    parse_units,
)

ROOT = Path(__file__).parent
COLLECTED = ROOT / "수집_공고.csv"
API = "https://opendata.alio.go.kr/new/v1/recruit"
POSTING_URL = "https://job.alio.go.kr/recruitview.do?idx={}"
KST = timezone(timedelta(hours=9))
PAGE_SIZE = 100
HIRE_TYPES = {"정규직", "무기계약직", "청년인턴(채용형)"}
ENTRY_LEVELS = {"신입", "신입+경력"}
RESULT_WAIT_DAYS = 180  # 이보다 오래 결과가 없으면 더 확인하지 않는다.

Row = dict[str, str]


def load_key() -> str:
    key = os.environ.get("ALIO_API_KEY", "")
    secrets = ROOT / ".streamlit" / "secrets.toml"
    if not key and secrets.exists():
        key = tomllib.loads(secrets.read_text(encoding="utf-8")).get("ALIO_API_KEY", "")
    if not key.strip():
        raise SystemExit("ALIO_API_KEY가 없습니다. .streamlit/secrets.toml을 확인하세요.")
    return key.strip()


def call_api(operation: str, key: str, **params: str | int) -> dict:
    # GET은 지원하지 않는다. 키를 본문으로 보내 URL이나 오류 메시지에 남지 않게 한다.
    body = urllib.parse.urlencode({"serviceKey": key, **params}).encode()
    request = urllib.request.Request(f"{API}/{operation}.do", data=body)
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.load(response)
    if data.get("resultCode") != 200:
        raise RuntimeError(f"API 오류({operation}): {data.get('resultMsg')}")
    return data


def list_ongoing(key: str) -> list[dict]:
    postings, page = {}, 1
    while True:
        data = call_api("list", key, ongoingYn="Y", numOfRows=PAGE_SIZE, pageNo=page)
        postings.update({p["recrutPblntSn"]: p for p in data["result"]})
        if not data["result"] or page * PAGE_SIZE >= data["totalCount"]:
            return list(postings.values())
        page += 1


def is_target(posting: dict) -> bool:
    types = {t.strip() for t in (posting["hireTypeNmLst"] or "").split(",")}
    return bool(types & HIRE_TYPES) and posting["recrutSeNm"] in ENTRY_LEVELS


def one_line(text: str | None) -> str:
    lines = (line.strip() for line in re.split(r"[\r\n]+", text or ""))
    return " / ".join(line for line in lines if line)


def short_date(ymd: str) -> str:
    return f"{ymd[2:4]}.{ymd[4:6]}.{ymd[6:8]}"


def daegu_gyeongbuk(regions: str) -> str:
    names = {r.strip() for r in regions.split(",")}
    if not names & {"대구", "경북"}:
        return ""
    return "단독" if names <= {"대구", "경북"} else "포함"


def to_rows(posting: dict, today: date) -> list[Row]:
    names = list(dict.fromkeys(s["recrutPbancTtl"].strip() for s in posting["steps"]))
    it_names = [
        n for n in names if IT_PATTERN.search(n) and not NOT_IT_PATTERN.search(n)
    ]
    regions = posting["workRgnNmLst"] or ""
    base = {
        "기관": posting["instNm"],
        "공고명": one_line(posting["recrutPbancTtl"]),
        "최종합격": "",
        "경쟁률": "",
        "접수기간": f"{short_date(posting['pbancBgngYmd'])} ~ {short_date(posting['pbancEndYmd'])}",
        "채용구분": posting["recrutSeNm"],
        "근무지": regions,
        "대구경북": daegu_gyeongbuk(regions),
        "응시자격": one_line(posting["aplyQlfcCn"]),
        "우대": one_line(posting["prefCn"]),
        "전형": one_line(posting["scrnprcdrMthdExpln"]),
        "공고": POSTING_URL.format(posting["recrutPblntSn"]),
        "수집일": today.isoformat(),
    }
    if it_names:
        return [
            {**base, "직렬": n, "구분": LIMITED if LIMITED_PATTERN.search(n) else "일반"}
            for n in it_names
        ]
    if "정보통신" not in (posting["ncsCdNmLst"] or ""):
        return []
    # 분야는 정보통신인데 직렬명으로는 알 수 없으면 추측하지 않는다.
    more = f" 외 {len(names) - 5}개" if len(names) > 5 else ""
    label = f"(전산 여부 미확인) {', '.join(names[:5])}{more}"
    return [{**base, "직렬": label, "구분": UNCONFIRMED}]


def read_rows(path: Path) -> list[Row]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def group_by_url(rows: list[Row]) -> dict[str, list[Row]]:
    groups: dict[str, list[Row]] = {}
    for row in rows:
        groups.setdefault(row["공고"], []).append(row)
    return groups


def awaits_result(rows: list[Row], today: date) -> bool:
    end = datetime.strptime(rows[0]["접수기간"][-8:], "%y.%m.%d").date()
    closed_recently = end < today <= end + timedelta(days=RESULT_WAIT_DAYS)
    return closed_recently and any(
        r["구분"] != UNCONFIRMED and not r["경쟁률"] for r in rows
    )


def with_results(rows: list[Row], today: date) -> list[Row] | None:
    """원문에 새 결과가 있으면 채운 행을, 없으면 None을 돌려준다."""
    try:
        units = {u["직렬"]: u for u in parse_units(fetch(rows[0]["공고"], None))}
    except OSError as error:
        print(f"원문을 못 읽어 건너뜀: {rows[0]['공고']} ({type(error).__name__})")
        return None
    updated, changed = [], False
    for row in rows:
        unit = units.get(row["직렬"])
        if unit and unit["경쟁률"] and not row["경쟁률"]:
            row = {**row, **unit, "수집일": today.isoformat()}
            changed = True
        updated.append(row)
    return updated if changed else None


def main() -> None:
    key, today = load_key(), datetime.now(KST).date()
    collected = group_by_url(read_rows(COLLECTED))
    before = set(collected)

    ongoing = list_ongoing(key)
    targets = [p for p in ongoing if is_target(p)]
    with ThreadPoolExecutor(3) as pool:
        details = list(
            pool.map(
                lambda p: call_api("detail", key, sn=p["recrutPblntSn"])["result"], targets
            )
        )
    for detail in details:
        rows = to_rows(detail, today)
        url = POSTING_URL.format(detail["recrutPblntSn"])
        if rows:
            collected[url] = rows
        else:
            collected.pop(url, None)

    waiting = [
        rows
        for rows in {**group_by_url(read_rows(BASE)), **collected}.values()
        if awaits_result(rows, today)
    ]
    with ThreadPoolExecutor(3) as pool:
        results = [r for r in pool.map(lambda r: with_results(r, today), waiting) if r]
    for rows in results:
        collected[rows[0]["공고"]] = rows

    fields = [*read_rows(BASE)[0], "수집일"]
    temporary = COLLECTED.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, restval="")
        writer.writeheader()
        writer.writerows(row for rows in collected.values() for row in rows)
    temporary.replace(COLLECTED)  # 도중에 실패해도 기존 파일이 깨지지 않는다.
    print(
        f"진행 중 {len(ongoing)}건, 대상 {len(targets)}건, "
        f"새로 담은 공고 {len(set(collected) - before)}건, "
        f"결과 확인 {len(waiting)}건 중 {len(results)}건 갱신"
    )


if __name__ == "__main__":
    main()
