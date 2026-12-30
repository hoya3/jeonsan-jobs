"""잡알리오 공개 목록에서 연도별 전산직 채용 결과(합격자, 경쟁률)를 모은다. 인증키가 필요 없다.

사용법: uv run python collect_history.py [--years 2024 2025 2026] [--cache 폴더]
"""

import argparse
import csv
import html
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fill_units import (
    IT_PATTERN,
    LIMITED,
    LIMITED_PATTERN,
    NOT_IT_PATTERN,
    fetch,
    parse_units,
)

OUTPUT = Path(__file__).parent / "연도별_결과.csv"
LIST_URL = "https://job.alio.go.kr/recruit.do"
POSTING_URL = "https://job.alio.go.kr/recruitview.do?idx={}"
PAGE_SIZE = 100
BASE_FILTER = {
    "work_type": ["R1010", "R1030", "R1070"],  # 정규직, 무기계약직, 채용형 인턴
    "career": ["R2010", "R2030"],  # 신입, 신입+경력
    "order": "REG_DATE",
    "sort": "DESC",
    "pageSet": PAGE_SIZE,
}
# 기관마다 분류를 다르게 넣어서 두 조건의 합집합을 쓴다.
IT_FILTERS = [{"detail_code": "R600020"}, {"area": "R8018"}]  # 정보통신 분야, 전산직
TEMPORARY_PATTERN = re.compile(r"기간제|기간계약|체험|대체|위촉|촉탁|(?<!무기)계약직")
LIMITED_TITLE_PATTERN = re.compile(
    r"보훈 채용|보훈대상자 채용|\((?:보훈|장애인)\) 채용공고|고졸 신입"
)
FIELDS = [
    "연도", "기관", "공고명", "직렬", "구분", "최종합격", "경쟁률", "접수기간",
    "채용구분", "근무지", "공고",
]


def list_ids(year: int, it_filter: dict[str, str]) -> list[str]:
    ids: list[str] = []
    page = 1
    while True:
        query = urllib.parse.urlencode(
            {
                **BASE_FILTER,
                **it_filter,
                "s_date": f"{year}.01.01",
                "e_date": f"{year}.12.31",
                "pageNo": page,
            },
            doseq=True,
        )
        request = urllib.request.Request(
            f"{LIST_URL}?{query}", headers={"User-Agent": "Mozilla/5.0"}
        )
        with urllib.request.urlopen(request, timeout=40) as response:
            body = response.read().decode("utf-8", errors="replace")
        found = re.findall(r'name="idxs" value="(\d+)"', body)
        ids += found
        if len(found) < PAGE_SIZE:
            return ids
        page += 1
        time.sleep(0.5)


def parse_posting(page: str) -> dict[str, str]:
    text = re.sub(r"(?s)<(script|style).*?</\1>", "", page)
    text = html.unescape(re.sub(r"<[^>]+>", "\n", text))
    text = re.sub(r"\s*\n\s*", "\n", text)

    def value(label: str) -> str:
        match = re.search(rf"\n{label}\n([^\n]*)", text)
        return match[1].strip() if match else ""

    head = re.search(r"\n([^\n]+)\n([^\n]+)\n공고 URL :", text)
    return {
        "기관": head[1].strip() if head else "",
        "공고명": head[2].strip() if head else "",
        "접수기간": value("채용기간"),
        "채용구분": value("채용구분"),
        "근무지": value("근무지"),
    }


def to_rows(posting_id: str, page: str) -> list[dict[str, str]]:
    posting = parse_posting(page)
    if not posting["기관"] or not posting["접수기간"]:
        raise ValueError(f"페이지 구조가 다릅니다: {posting_id}")
    rows = []
    for unit in parse_units(page):
        name = unit["직렬"]
        if not IT_PATTERN.search(name) or NOT_IT_PATTERN.search(name):
            continue
        if TEMPORARY_PATTERN.search(name):
            continue
        limited = LIMITED_PATTERN.search(name) or LIMITED_TITLE_PATTERN.search(
            posting["공고명"]
        )
        rows.append(
            {
                **posting,
                **unit,
                "연도": f"20{posting['접수기간'][:2]}",
                "구분": LIMITED if limited else "일반",
                "공고": POSTING_URL.format(posting_id),
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--years", type=int, nargs="+", default=[2024, 2025, 2026])
    parser.add_argument("--cache", type=Path, help="받은 페이지를 저장할 폴더")
    args = parser.parse_args()
    if args.cache:
        args.cache.mkdir(parents=True, exist_ok=True)

    jobs = [(year, f) for year in args.years for f in IT_FILTERS]
    with ThreadPoolExecutor(3) as pool:
        ids = sorted({i for found in pool.map(lambda j: list_ids(*j), jobs) for i in found})
    print(f"후보 공고 {len(ids)}건", flush=True)

    def load(posting_id: str) -> list[dict[str, str]]:
        try:
            return to_rows(posting_id, fetch(POSTING_URL.format(posting_id), args.cache))
        except (OSError, ValueError) as error:
            print(f"건너뜀 {posting_id}: {type(error).__name__} {error}", flush=True)
            return []

    with ThreadPoolExecutor(3) as pool:
        rows = [row for found in pool.map(load, ids) for row in found]
    rows.sort(key=lambda r: (r["기관"], r["접수기간"], r["직렬"]))
    with OUTPUT.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"전산 직렬 {len(rows)}행, 공고 {len({r['공고'] for r in rows})}건")


if __name__ == "__main__":
    main()
