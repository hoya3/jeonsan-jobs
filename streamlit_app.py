from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import streamlit as st

BASE_CSV = Path(__file__).parent / "2026_전산직_채용공고_보완.csv"  # fill_units.py로 만든다
COLLECTED_CSV = Path(__file__).parent / "수집_공고.csv"  # collect.py로 갱신한다
HISTORY_CSV = Path(__file__).parent / "연도별_결과.csv"  # collect_history.py로 만든다
BASE_AS_OF = "2026-12-30"
KST = timezone(timedelta(hours=9))
NATIONWIDE_MIN_REGIONS = 10
# CSV의 구분이 "일반"이어도 공고명에 제한 전형이 드러나는 경우를 잡는다.
LIMITED_PATTERN = r"보훈 채용|보훈대상자 채용|\((?:보훈|장애인)\) 채용공고|고졸 신입"

REGIONS = [
    "서울", "경기", "인천", "강원", "대전", "세종", "충북", "충남", "광주",
    "전북", "전남", "대구", "경북", "부산", "울산", "경남", "제주", "해외",
]

# 표시 이름 -> 원문에서 찾을 단어. 판정이 아니라 언급 여부만 본다.
CERT_KEYWORDS = {
    "정보처리": ["정보처리"],
    "정보보안": ["정보보안기사", "정보보안산업기사", "정보보안(산업)기사", "정보보안 기사"],
    "빅데이터": ["빅데이터분석"],
    "SQLD·SQLP": ["SQLD", "SQLP", "SQL개발자", "SQL전문가"],
    "한국사": ["한국사"],
    "어학": ["TOEIC", "토익", "어학"],
}
STAGE_KEYWORDS = {
    "필기": ["필기"],
    "NCS": ["NCS", "직업기초"],
    "전공": ["전공", "직무수행능력"],
    "인성검사": ["인성검사", "인성 검사"],
    "발표면접": ["발표", "PT"],
    "토론면접": ["토론", "토의"],
}


def find_keywords(text: str, keywords: dict[str, list[str]]) -> list[str]:
    return [name for name, words in keywords.items() if any(w in text for w in words)]


def parse_regions(text: str) -> list[str]:
    # "전남광주"는 전남과 광주를 합친 표기라 둘 다로 본다.
    parts = text.replace("전남광주", "전남,광주").split(",")
    return list(dict.fromkeys(p.strip() for p in parts if p.strip()))


def region_label(regions: list[str]) -> str:
    if len(regions) >= NATIONWIDE_MIN_REGIONS:
        return f"전국 {len(regions)}개 지역"
    return ", ".join(regions)


def read_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)


@st.cache_data(max_entries=2)
def load_postings(modified: tuple[float, ...]) -> pd.DataFrame:
    # modified는 파일이 바뀌면 캐시를 새로 만들기 위한 값이다.
    df = read_csv(BASE_CSV).assign(수집일=BASE_AS_OF)
    if COLLECTED_CSV.exists():
        collected = read_csv(COLLECTED_CSV)
        # 같은 공고는 나중에 수집한 내용을 쓴다.
        df = pd.concat(
            [df[~df["공고"].isin(collected["공고"])], collected], ignore_index=True
        )
    period = df["접수기간"].str.split(" ~ ", expand=True)
    df["시작일"] = pd.to_datetime(period[0], format="%y.%m.%d")
    df["마감일"] = pd.to_datetime(period[1], format="%y.%m.%d")
    df["합격자"] = pd.to_numeric(df["최종합격"], errors="coerce")
    rate = df["경쟁률"].str.replace(",", "").str.removesuffix(":1")
    # 합격자 0명은 경쟁률이 0:1로 적혀 있어 통계에서 뺀다.
    df["경쟁률값"] = pd.to_numeric(rate, errors="coerce").where(df["합격자"] > 0)
    df["지역목록"] = df["근무지"].map(parse_regions)
    df["지역"] = df["지역목록"].map(region_label)
    df["자격증·어학"] = (df["응시자격"] + "\n" + df["우대"]).map(
        lambda t: find_keywords(t, CERT_KEYWORDS)
    )
    df["전형 키워드"] = df["전형"].map(lambda t: find_keywords(t, STAGE_KEYWORDS))
    df["확정"] = df["구분"] != "확인 필요"
    texts = df["공고명"] + df["응시자격"] + df["우대"] + df["전형"]
    df["전산 모집"] = "확인 필요"
    df.loc[texts.str.contains("전산"), "전산 모집"] = "원문에 전산 언급"
    df.loc[df["확정"], "전산 모집"] = "확인됨"
    df["제한"] = df["구분"].str.startswith("제한") | df["공고명"].str.contains(
        LIMITED_PATTERN
    )
    return df


@st.cache_data(max_entries=2)
def load_history(modified: float) -> pd.DataFrame:
    df = read_csv(HISTORY_CSV)
    df["합격자"] = pd.to_numeric(df["최종합격"], errors="coerce")
    rate = df["경쟁률"].str.replace(",", "").str.removesuffix(":1")
    df["경쟁률값"] = pd.to_numeric(rate, errors="coerce").where(df["합격자"] > 0)
    df["마감일"] = pd.to_datetime(df["접수기간"].str[-8:], format="%y.%m.%d")
    df["지역목록"] = df["근무지"].map(parse_regions)
    df["제한"] = df["구분"].str.startswith("제한")
    return df


def compare_years(df: pd.DataFrame, years: list[str]) -> pd.DataFrame:
    """기관별로 연도마다 합격자 합계와 경쟁률(전체 지원자 / 전체 합격자)을 구한다."""
    done = df.dropna(subset=["경쟁률값"])
    totals = (
        done.assign(지원자=done["경쟁률값"] * done["합격자"])
        .groupby(["기관", "연도"])[["지원자", "합격자"]]
        .sum()
    )
    totals["경쟁률"] = totals["지원자"] / totals["합격자"]
    table = totals[["경쟁률", "합격자"]].unstack("연도")
    columns = [(kind, year) for kind in ("경쟁률", "합격자") for year in years]
    table = table.reindex(columns=pd.MultiIndex.from_tuples(columns))
    table.columns = [f"{year} {kind}" for kind, year in columns]
    table.insert(0, "결과 있는 연도", table[[f"{y} 경쟁률" for y in years]].count(axis=1))
    return table.reset_index()


def add_status(df: pd.DataFrame, today: date) -> pd.DataFrame:
    now = pd.Timestamp(today)
    status = pd.Series("접수 중", index=df.index)
    status[df["시작일"] > now] = "접수 예정"
    status[df["마감일"] < now] = "마감"
    return df.assign(상태=status)


def summarize_orgs(df: pd.DataFrame) -> pd.DataFrame:
    return (
        df.groupby("기관")
        .agg(
            공고=("공고", "nunique"),
            모집단위=("직렬", "size"),
            합격자=("합격자", lambda s: s.sum(min_count=1)),
            경쟁률_중앙=("경쟁률값", "median"),
            경쟁률_최저=("경쟁률값", "min"),
            경쟁률_최고=("경쟁률값", "max"),
            전형=("전형 키워드", lambda s: [k for k in STAGE_KEYWORDS if any(k in v for v in s)]),
            최근마감=("마감일", "max"),
        )
        .reset_index()
        .sort_values(["경쟁률_중앙", "기관"], na_position="last")
        .reset_index(drop=True)
    )


def apply_filters(
    df: pd.DataFrame, query: str, regions: list[str], hide_limited: bool
) -> pd.DataFrame:
    if query.strip():
        haystack = df["기관"] + " " + df["공고명"] + " " + df["직렬"]
        df = df[haystack.str.contains(query.strip(), case=False, regex=False)]
    if regions:
        df = df[df["지역목록"].map(lambda v: bool(set(v) & set(regions)))]
    return df[~df["제한"]] if hide_limited else df


def show_source_text(title: str, text: str) -> None:
    with st.expander(title):
        # 원문의 기호가 마크다운으로 해석되지 않게 st.text를 쓴다.
        st.text(text.replace(" / ", "\n") or "내용 없음")


def show_posting(row: pd.Series) -> None:
    with st.container(border=True):
        st.subheader(row["기관"], anchor=False)
        st.text(f"{row['공고명']}\n{row['직렬']}")
        rate = "공개 전 또는 없음" if pd.isna(row["경쟁률값"]) else f"{row['경쟁률값']:g}:1"
        st.table(
            {
                "접수기간": f"{row['시작일']:%Y-%m-%d} ~ {row['마감일']:%Y-%m-%d} ({row['상태']})",
                "근무지": ", ".join(row["지역목록"]),
                "채용구분": row["채용구분"],
                "전산 모집": row["전산 모집"],
                "지원 제한": "보훈·장애·고졸 등 제한" if row["제한"] else "표시 없음",
                "경쟁률": rate,
            },
            border="horizontal",
            width="content",
            alt="선택한 공고 요약",
        )
        st.link_button("잡알리오 원문 보기", row["공고"], icon=":material/open_in_new:")
        show_source_text("응시자격", row["응시자격"])
        show_source_text("우대사항", row["우대"])
        show_source_text("전형 절차", row["전형"])


RATE_COLUMN = st.column_config.NumberColumn("경쟁률", format="%.1f : 1")

st.set_page_config(
    page_title="전산직 채용 모아보기", page_icon=":material/work:", layout="wide"
)
st.header("전산직 채용 모아보기", anchor=False)

modified = tuple(p.stat().st_mtime for p in (BASE_CSV, COLLECTED_CSV) if p.exists())
postings = add_status(load_postings(modified), datetime.now(KST).date())
st.caption(
    "공공기관 전산직 공고를 기관별로 비교합니다. "
    f"출처: 잡알리오(job.alio.go.kr), 최근 갱신 {postings['수집일'].max()}"
)

query = st.text_input(
    "기관·직렬 검색", key="q", bind="query-params", placeholder="예: 한국전력, 정보보안"
)
with st.expander("필터: 근무지, 자격증, 제한 공고", icon=":material/tune:"):
    regions = st.pills(
        "근무지", REGIONS, selection_mode="multi", key="region", bind="query-params"
    )
    certs = st.pills(
        "자격증·어학 언급",
        list(CERT_KEYWORDS),
        selection_mode="multi",
        key="cert",
        bind="query-params",
        help="응시자격이나 우대사항 원문에 하나라도 나오는 공고입니다. 필수인지 가점인지는 원문을 확인하세요.",
    )
    hide_limited = st.toggle(
        "보훈·장애·고졸 제한 공고 숨기기", value=True, key="open_only", bind="query-params"
    )

# 필터를 접어도 무엇이 걸려 있는지 보이게 한다.
active = [*regions, *certs] + ([] if hide_limited else ["제한 공고 포함"])
if active:
    st.caption(f"적용된 필터: {', '.join(active)}")

filtered = apply_filters(postings, query, regions, hide_limited)
if certs:
    filtered = filtered[filtered["자격증·어학"].map(lambda v: bool(set(v) & set(certs)))]

confirmed = filtered[filtered["확정"]]

# 필터가 바뀌면 행 순서도 바뀌므로 표의 key를 바꿔 이전 선택을 지운다.
filter_id = f"{query}-{regions}-{certs}-{hide_limited}"

year_tab, compare_tab, search_tab = st.tabs(["연도 비교", "2026년 기관 비교", "공고 찾기"])

with year_tab:
    if not HISTORY_CSV.exists():
        st.info("연도별 결과 파일이 없습니다. collect_history.py를 먼저 실행하세요.")
    else:
        history = load_history(HISTORY_CSV.stat().st_mtime)
        years = sorted(history["연도"].unique())
        if certs:
            st.caption("자격증·어학 필터는 이 탭에 적용되지 않습니다.")
        only_repeated = st.toggle("2개 연도 이상 결과가 있는 기관만", value=True, key="repeated")
        matched = apply_filters(history, query, regions, hide_limited)
        yearly = compare_years(matched, years)
        if only_repeated:
            yearly = yearly[yearly["결과 있는 연도"] >= 2]
        yearly = yearly.sort_values(
            ["결과 있는 연도", f"{years[-1]} 합격자", "기관"],
            ascending=[False, False, True],
        ).reset_index(drop=True)
        if yearly.empty:
            st.info("조건에 맞는 연도별 결과가 없습니다. 필터를 줄여보세요.")
        else:
            st.caption(f"기관 {len(yearly)}곳입니다. 행을 선택하면 연도별 직렬이 나옵니다.")
            year_event = st.dataframe(
                yearly,
                column_config={
                    "기관": st.column_config.TextColumn(pinned=True),
                    "결과 있는 연도": None,
                    **{
                        f"{y} 경쟁률": st.column_config.NumberColumn(format="%.1f : 1")
                        for y in years
                    },
                    **{
                        f"{y} 합격자": st.column_config.NumberColumn(format="%d명")
                        for y in years
                    },
                },
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
                key=f"years-{query}-{regions}-{hide_limited}-{only_repeated}",
                alt="기관별 전산직 경쟁률과 합격자 수의 연도별 비교",
            )
            if year_event.selection.rows:
                org = yearly.iloc[year_event.selection.rows[0]]["기관"]
                st.subheader(f"{org} 연도별 전산직", anchor=False)
                st.dataframe(
                    matched[matched["기관"] == org].sort_values("마감일", ascending=False)[
                        ["연도", "공고명", "직렬", "마감일", "합격자", "경쟁률값", "공고"]
                    ],
                    column_config={
                        "마감일": st.column_config.DateColumn(format="YYYY-MM-DD"),
                        "합격자": st.column_config.NumberColumn(format="%d명"),
                        "경쟁률값": RATE_COLUMN,
                        "공고": st.column_config.LinkColumn("원문", display_text="열기"),
                    },
                    hide_index=True,
                    alt="선택한 기관의 연도별 전산 직렬과 결과",
                )

        st.caption(
            "연도별 경쟁률은 그해 전산직 전체 지원자를 전체 합격자로 나눈 값입니다. "
            "기간제와 대체인력은 뺐고, 아직 결과가 안 나온 공고는 포함되지 않습니다."
        )

with compare_tab:
    if confirmed.empty:
        st.info("조건에 맞는 공고가 없습니다. 필터를 줄여보세요.")
    else:
        median_rate = confirmed["경쟁률값"].median()
        with st.container(horizontal=True):
            st.metric("전산 모집 확인된 기관", f"{confirmed['기관'].nunique()}곳", border=True)
            st.metric("전산 모집 확인된 공고", f"{confirmed['공고'].nunique()}건", border=True)
            st.metric(
                "접수 중 (미확인 포함)",
                f"{filtered.loc[filtered['상태'] == '접수 중', '공고'].nunique()}건",
                border=True,
            )
            st.metric(
                "경쟁률 중앙값",
                "-" if pd.isna(median_rate) else f"{median_rate:.0f} : 1",
                border=True,
            )
        orgs = summarize_orgs(confirmed)
        st.caption("전산직 모집이 확인된 공고만 모아 경쟁률이 낮은 순으로 보여줍니다. 행을 선택하면 그 기관의 공고 이력이 나옵니다.")
        org_event = st.dataframe(
            orgs,
            column_config={
                "기관": st.column_config.TextColumn(pinned=True),
                "합격자": st.column_config.NumberColumn("합격자 합계", format="%d명"),
                "경쟁률_중앙": st.column_config.NumberColumn("경쟁률 중앙값", format="%.1f : 1"),
                "경쟁률_최저": st.column_config.NumberColumn("최저", format="%.1f : 1"),
                "경쟁률_최고": st.column_config.NumberColumn("최고", format="%.1f : 1"),
                "전형": st.column_config.ListColumn("전형 키워드"),
                "최근마감": st.column_config.DateColumn("최근 마감일", format="YYYY-MM-DD"),
            },
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key=f"orgs-{filter_id}",
            alt="기관별 전산직 공고 수, 합격자, 경쟁률, 전형 비교",
        )
        if org_event.selection.rows:
            org = orgs.iloc[org_event.selection.rows[0]]["기관"]
            org_postings = confirmed[confirmed["기관"] == org].sort_values("마감일", ascending=False)
            st.subheader(f"{org} 공고 이력", anchor=False)
            st.dataframe(
                org_postings[["공고명", "직렬", "마감일", "합격자", "경쟁률값", "전형 키워드", "공고"]],
                column_config={
                    "마감일": st.column_config.DateColumn(format="YYYY-MM-DD"),
                    "합격자": st.column_config.NumberColumn(format="%d명"),
                    "경쟁률값": RATE_COLUMN,
                    "공고": st.column_config.LinkColumn("원문", display_text="열기"),
                },
                hide_index=True,
                alt="선택한 기관의 전산직 공고 이력",
            )

with search_tab:
    status = st.segmented_control(
        "접수 상태",
        ["접수 중", "접수 예정", "마감", "전체"],
        default="접수 중",
        required=True,
        key="status",
    )
    listed = filtered if status == "전체" else filtered[filtered["상태"] == status]
    listed = listed.sort_values("마감일", ascending=status != "마감").reset_index(drop=True)
    if listed.empty:
        st.info(f"'{status}' 상태인 공고가 없습니다. 다른 상태를 선택해보세요.")
    else:
        st.caption(f"모집단위 {len(listed)}개입니다. 행을 선택하면 자격과 전형 원문이 나옵니다.")
        if not listed["확정"].all():
            st.warning(
                "'확인됨'이 아닌 공고는 전산직을 실제로 뽑는지 확정되지 않았습니다. "
                "원문에서 모집분야를 확인하세요."
            )
        posting_event = st.dataframe(
            listed[["기관", "직렬", "전산 모집", "상태", "마감일", "지역", "경쟁률값", "자격증·어학", "공고"]],
            column_config={
                "기관": st.column_config.TextColumn(pinned=True),
                "마감일": st.column_config.DateColumn(format="YYYY-MM-DD"),
                "경쟁률값": RATE_COLUMN,
                "자격증·어학": st.column_config.ListColumn("자격증·어학 언급"),
                "공고": st.column_config.LinkColumn("원문", display_text="열기"),
            },
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key=f"postings-{filter_id}-{status}",
            alt="조건에 맞는 전산직 공고 목록",
        )
        if posting_event.selection.rows:
            show_posting(listed.iloc[posting_event.selection.rows[0]])

st.divider()
st.caption(
    "키워드는 원문에서 자동으로 찾은 것이라 다른 직렬의 조건이 섞이거나 빠질 수 있습니다. "
    "지원 전에 반드시 원문을 확인하세요. 합격자가 0명이거나 결과가 없는 공고는 경쟁률 계산에서 뺐습니다."
)
