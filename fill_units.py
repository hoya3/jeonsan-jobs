"""CSV에서 직렬을 못 가져온 공고(전산 인원 미확인)를 잡알리오 원문의 직렬 목록으로 채운다.

사용법: uv run python fill_units.py [--cache 폴더]
원본 CSV는 그대로 두고 보완한 CSV를 새로 만든다.
"""

import argparse
import csv
import html
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SOURCE = Path(__file__).parent / "2026_전산직_채용공고.csv"
OUTPUT = Path(__file__).parent / "2026_전산직_채용공고_보완.csv"
UNCONFIRMED = "확인 필요"
LIMITED = "제한(보훈·장애·고졸)"

IT_PATTERN = re.compile(
    r"전산|ICT|(?<![A-Za-z])IT(?![A-Za-z])|SW개발|소프트웨어|교육시스템|정보기술|정보보안|정보보호|정보운영|정보시스템|정보관리|정보화|정보통신"
    r"|네트워크|컴퓨터|데이터|디지털|인공지능|(?<![A-Z])AI(?![A-Z])|\(정보\)"
)
# 이름에 IT 단어가 있어도 전산직으로 보기 어려운 직렬
NOT_IT_PATTERN = re.compile(r"의료정보관리사|병리|의료기기(?!통합)|시설관리|소재 연구|상하수도|ICT-통신|체험형")
LIMITED_PATTERN = re.compile(r"보훈|장애|고졸|고교|사회형평")
UNIT_PATTERN = re.compile(
    r"\n([^\n]+)\n구분\n선발인원\n응시인원\n결과 확정일\n"
    r"(.*?)(?=\n[^\n]+\n구분\n선발인원|\n공고문\n)",
    re.S,
)


def fetch(url: str, cache: Path | None) -> str:
    cached = cache / f"{url.split('=')[-1]}.html" if cache else None
    if cached and cached.exists():
        return cached.read_text(encoding="utf-8", errors="replace")
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        body = response.read()
    time.sleep(0.5)  # 사이트에 부담을 주지 않게 간격을 둔다.
    if cached:
        cached.write_bytes(body)
    return body.decode("utf-8", errors="replace")


def parse_units(page: str) -> list[dict[str, str]]:
    text = re.sub(r"(?s)<(script|style).*?</\1>", "", page)
    text = html.unescape(re.sub(r"<[^>]+>", "\n", text))
    text = re.sub(r"\s*\n\s*", "\n", text)
    units = []
    for name, block in UNIT_PATTERN.findall(text):
        hired = re.search(r"최종\n([\d,]+)명", block)
        rate = re.search(r"최종 경쟁률\s*([\d.,]+)\s*대", block)
        units.append(
            {
                "직렬": name.strip(),
                "최종합격": hired[1].replace(",", "") if hired and rate else "",
                "경쟁률": f"{rate[1]}:1" if hired and rate else "",
            }
        )
    return units


def fill(row: dict[str, str], units: list[dict[str, str]]) -> list[dict[str, str]]:
    it_units = [
        u
        for u in units
        if IT_PATTERN.search(u["직렬"]) and not NOT_IT_PATTERN.search(u["직렬"])
    ]
    if it_units:
        return [
            {**row, **u, "구분": LIMITED if LIMITED_PATTERN.search(u["직렬"]) else "일반"}
            for u in it_units
        ]
    # 이름으로 판단할 수 없으면 추측하지 않고 모집 직렬만 보여준다.
    names = ", ".join(u["직렬"] for u in units[:5])
    more = f" 외 {len(units) - 5}개" if len(units) > 5 else ""
    return [{**row, "직렬": f"(전산 여부 미확인) {names}{more}"}] if units else [row]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path, help="받은 페이지를 저장할 폴더")
    cache = parser.parse_args().cache
    if cache:
        cache.mkdir(parents=True, exist_ok=True)

    with SOURCE.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    urls = [r["공고"] for r in rows if r["구분"] == UNCONFIRMED]
    with ThreadPoolExecutor(3) as pool:
        pages = dict(zip(urls, pool.map(lambda u: fetch(u, cache), urls)))

    filled = []
    for row in rows:
        if row["공고"] in pages and row["구분"] == UNCONFIRMED:
            filled += fill(row, parse_units(pages[row["공고"]]))
        else:
            filled.append(row)

    with OUTPUT.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(filled)
    left = sum(r["구분"] == UNCONFIRMED for r in filled)
    print(f"원본 {len(rows)}행 -> 보완 {len(filled)}행, 미확인 {len(urls)}건 -> {left}건")


if __name__ == "__main__":
    main()
