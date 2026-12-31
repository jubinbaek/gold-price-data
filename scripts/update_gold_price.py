#!/usr/bin/env python3
"""금 시세 확인 미니앱용 latest.json 자동 갱신 스크립트.

자동 갱신 대상 (전부 무료·API 키 불필요):
  1) 한국금거래소 고시 시세 (금 시세 코리아 https://goldpricekorea.com/)
     - 페이지의 Nuxt payload(__NUXT_DATA__)에서 최신 일별 살 때/팔 때 값을 읽는다.
     - 24K / 18K / 14K / 백금 / 은 + 현재 달 일별 시세(dec_daily 차트)까지 갱신한다.
  2) (선택 보강) 국제 금 현물(XAU/USD, api.gold-api.com) + 원/달러 환율
     - Yahoo Finance → open.er-api.com → frankfurter.app 순서로 무료 소스에서 읽는다.
     - 실패하면 기존 intl1don 값을 그대로 둔다.

원칙:
  - 읽지 못한 값은 절대 지어내지 않는다. 실패하면 기존 latest.json 값을 유지한다.
  - 시세·차트가 이전과 같으면 파일을 다시 쓰지 않는다(불필요한 커밋 방지, --force 로 강제 가능).
  - latest.json 스키마: gold-price-v1 (quote + chart, 앱의 index.html applyLivePayload 와 동일).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

KST = timezone(timedelta(hours=9))
UA = "gold-price-data-updater/1.0 (+https://github.com/jubinbaek/gold-price-data)"
GOLD_SITE_URL = "https://goldpricekorea.com/"
GOLD_HISTORY_URL = "https://goldpricekorea.com/history/pure/{year}-{month:02d}"
XAU_URL = "https://api.gold-api.com/price/XAU"
USDKRW_URLS = [
    "https://query1.finance.yahoo.com/v8/finance/chart/KRW=X?interval=1m&range=1d",
    "https://open.er-api.com/v6/latest/USD",
    "https://api.frankfurter.app/latest?from=USD&to=KRW",
]
OZ_TO_GRAM = 31.1035
DON_GRAMS = 3.75

# 앱 화면에 실제로 보이는 값들. 이 값들이 그대로면 intl1don 같은 참고값만 달라져도
# latest.json 을 다시 쓰지 않아 불필요한 커밋을 만들지 않는다.
MATERIAL_QUOTE_KEYS = [
    "asOf", "source",
    "buy24", "buy24Diff", "buy24Pct", "sell24", "sell24Diff", "sell24Pct",
    "buy1g", "sell1g", "sell18", "sell18Pct", "sell14", "sell14Pct",
    "ptBuy", "ptBuyPct", "ptSell", "ptSellPct", "agBuy", "agBuyPct", "agSell", "agSellPct",
]


def log(msg: str) -> None:
    print(msg, flush=True)


def http_get(url: str, timeout: int = 20, accept: str = "*/*") -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": accept,
            "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.6",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return res.read()


# ---------------------------------------------------------------------------
# Nuxt __NUXT_DATA__ (devalue flat array) decoder
# ---------------------------------------------------------------------------
def decode_nuxt_payload(html: str) -> Any:
    m = re.search(
        r'<script[^>]+id="__NUXT_DATA__"[^>]*>(.*?)</script>', html, re.S
    )
    if not m:
        raise ValueError("__NUXT_DATA__ script not found")
    arr = json.loads(m.group(1))
    cache: Dict[int, Any] = {}

    def resolve(ref: Any) -> Any:
        if isinstance(ref, bool) or ref is None:
            return ref
        if isinstance(ref, int):
            if ref < 0 or ref >= len(arr):
                return ref
            if ref in cache:
                return cache[ref]
            value = arr[ref]
            if isinstance(value, list):
                # ["Reactive", 12] / ["ShallowReactive", 3] 같은 Nuxt 래퍼
                if len(value) == 2 and isinstance(value[0], str) and isinstance(value[1], int):
                    out = resolve(value[1])
                    cache[ref] = out
                    return out
                out_list: List[Any] = []
                cache[ref] = out_list
                for item in value:
                    out_list.append(resolve(item))
                return out_list
            if isinstance(value, dict):
                out_dict: Dict[str, Any] = {}
                cache[ref] = out_dict
                for k, v in value.items():
                    out_dict[k] = resolve(v)
                return out_dict
            cache[ref] = value
            return value
        if isinstance(ref, list):
            return [resolve(x) for x in ref]
        if isinstance(ref, dict):
            return {k: resolve(v) for k, v in ref.items()}
        return ref

    return resolve(0)


def find_dict_with_key(obj: Any, key: str) -> Optional[Dict[str, Any]]:
    if isinstance(obj, dict):
        if key in obj:
            return obj
        for v in obj.values():
            found = find_dict_with_key(v, key)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = find_dict_with_key(v, key)
            if found is not None:
                return found
    return None


# ---------------------------------------------------------------------------
# 한국금거래소 고시 (금 시세 코리아)
# ---------------------------------------------------------------------------
def fetch_gold_latest() -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
    try:
        html = http_get(GOLD_SITE_URL, accept="text/html").decode("utf-8", "replace")
        payload = decode_nuxt_payload(html)
        holder = find_dict_with_key(payload, "gold-latest")
        latest = holder.get("gold-latest") if isinstance(holder, dict) else None
        days = None
        if isinstance(latest, dict) and isinstance(latest.get("days"), list):
            days = latest["days"]
        elif isinstance(latest, dict) and "date" in latest:
            days = [latest]
        elif isinstance(holder, dict) and isinstance(holder.get("days"), list):
            days = holder["days"]
        if not days:
            return None, "gold-latest.days 없음"
        cleaned: List[Dict[str, Any]] = []
        for d in days:
            if not isinstance(d, dict):
                continue
            if not isinstance(d.get("date"), str):
                continue
            needed = ["s_pure", "p_pure", "p_18k", "p_14k", "s_white", "p_white", "s_silver", "p_silver"]
            if not all(isinstance(d.get(k), (int, float)) and d[k] > 0 for k in needed):
                continue
            cleaned.append(d)
        if not cleaned:
            return None, "유효한 일별 시세 행 없음"
        cleaned.sort(key=lambda x: x["date"], reverse=True)
        return cleaned, None
    except Exception as exc:  # noqa: BLE001
        return None, f"goldpricekorea latest 실패: {exc}"


def fetch_history_month(year: int, month: int) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
    url = GOLD_HISTORY_URL.format(year=year, month=month)
    try:
        html = http_get(url, accept="text/html").decode("utf-8", "replace")
        payload = decode_nuxt_payload(html)
        holder = find_dict_with_key(payload, "rows")
        rows = holder.get("rows") if isinstance(holder, dict) else None
        if not isinstance(rows, list) or not rows:
            return None, f"{year}-{month:02d} rows 없음"
        cleaned = [
            r for r in rows
            if isinstance(r, dict)
            and isinstance(r.get("date"), str)
            and isinstance(r.get("s"), (int, float))
            and isinstance(r.get("p"), (int, float))
            and r["s"] > 0 and r["p"] > 0
        ]
        if not cleaned:
            return None, f"{year}-{month:02d} 유효한 rows 없음"
        cleaned.sort(key=lambda x: x["date"])
        return cleaned, None
    except Exception as exc:  # noqa: BLE001
        return None, f"goldpricekorea history {year}-{month:02d} 실패: {exc}"


def kst_as_of(time_value: str, date_value: str) -> str:
    """'2026-12-31 04:08:46.000Z' (UTC) → '2026-12-31 13:08' (KST)."""
    try:
        raw = time_value.strip().replace("Z", "+00:00").replace(" ", "T")
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(KST).strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        return date_value


def pct_change(cur: float, prev: Optional[float]) -> float:
    if not prev:
        return 0.0
    return round((cur - prev) / prev * 100.0, 2)


def diff_change(cur: float, prev: Optional[float]) -> float:
    if not prev:
        return 0
    return cur - prev


# ---------------------------------------------------------------------------
# 국제 금 현물 + 원/달러 (선택 보강)
# ---------------------------------------------------------------------------
def fetch_intl_1don() -> Tuple[Optional[int], Dict[str, Any], List[str]]:
    notes: List[str] = []
    info: Dict[str, Any] = {}
    xau: Optional[float] = None
    try:
        data = json.loads(http_get(XAU_URL, timeout=12, accept="application/json"))
        price = data.get("price")
        if isinstance(price, (int, float)) and price > 0:
            xau = float(price)
            info["xauUsd"] = xau
            info["xauUpdatedAt"] = data.get("updatedAt")
        else:
            notes.append("api.gold-api.com: price 없음")
    except Exception as exc:  # noqa: BLE001
        notes.append(f"api.gold-api.com 실패: {exc}")

    usdkrw: Optional[float] = None
    for url in USDKRW_URLS:
        try:
            raw = http_get(url, timeout=12, accept="application/json").decode("utf-8", "replace")
            data = json.loads(raw)
            rate: Optional[float] = None
            if "chart" in data:  # Yahoo Finance
                result = data.get("chart", {}).get("result") or []
                if result:
                    rate = result[0].get("meta", {}).get("regularMarketPrice")
            elif url.startswith("https://open.er-api.com"):
                rate = (data.get("rates") or {}).get("KRW")
            elif "rates" in data:
                rate = (data.get("rates") or {}).get("KRW")
            if isinstance(rate, (int, float)) and rate > 0:
                usdkrw = float(rate)
                info["usdKrw"] = usdkrw
                info["usdKrwSource"] = url.split("/")[2]
                break
        except Exception as exc:  # noqa: BLE001
            notes.append(f"{url.split('/')[2]} 실패: {exc}")

    if xau is None or usdkrw is None:
        return None, info, notes

    intl_1don = int(round(xau * usdkrw / OZ_TO_GRAM * DON_GRAMS))
    info["formula"] = "round(XAU_USD * USDKRW / 31.1035 * 3.75)"
    return intl_1don, info, notes


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def build_updated_latest(existing: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str], bool]:
    warnings: List[str] = []
    updated = json.loads(json.dumps(existing))  # deep copy
    base_quote = dict(existing.get("quote") or {})
    base_chart = dict(existing.get("chart") or {})
    material_changed = False

    # 1) 한국금거래소 고시 시세
    days, err = fetch_gold_latest()
    if err:
        warnings.append(err)
    if days:
        today = days[0]
        prev = days[1] if len(days) > 1 else None
        as_of = kst_as_of(str(today.get("time", "")), today["date"])
        if not as_of:
            as_of = today["date"]
        s_pure, p_pure = today["s_pure"], today["p_pure"]
        new_quote = dict(base_quote)
        new_quote.update(
            {
                "asOf": as_of,
                "source": "한국금거래소 고시",
                "buy24": s_pure,
                "buy24Diff": diff_change(s_pure, prev["s_pure"] if prev else None),
                "buy24Pct": pct_change(s_pure, prev["s_pure"] if prev else None),
                "sell24": p_pure,
                "sell24Diff": diff_change(p_pure, prev["p_pure"] if prev else None),
                "sell24Pct": pct_change(p_pure, prev["p_pure"] if prev else None),
                "buy1g": int(round(s_pure / DON_GRAMS)),
                "sell1g": int(round(p_pure / DON_GRAMS)),
                "sell18": today["p_18k"],
                "sell18Pct": pct_change(today["p_18k"], prev["p_18k"] if prev else None),
                "sell14": today["p_14k"],
                "sell14Pct": pct_change(today["p_14k"], prev["p_14k"] if prev else None),
                "ptBuy": today["s_white"],
                "ptBuyPct": pct_change(today["s_white"], prev["s_white"] if prev else None),
                "ptSell": today["p_white"],
                "ptSellPct": pct_change(today["p_white"], prev["p_white"] if prev else None),
                "agBuy": today["s_silver"],
                "agBuyPct": pct_change(today["s_silver"], prev["s_silver"] if prev else None),
                "agSell": today["p_silver"],
                "agSellPct": pct_change(today["p_silver"], prev["p_silver"] if prev else None),
            }
        )

        # 2) 국제 금 현물 + 환율 → intl1don (실패 시 기존 값 유지)
        intl_1don, intl_info, intl_notes = fetch_intl_1don()
        warnings.extend(intl_notes)
        if intl_1don:
            new_quote["intl1don"] = intl_1don
        elif not isinstance(new_quote.get("intl1don"), (int, float)):
            # 기존 값도 없으면 계산 가능한 값이 없으므로 키를 지어내지 않는다.
            new_quote.pop("intl1don", None)

        old_display = {k: base_quote.get(k) for k in MATERIAL_QUOTE_KEYS}
        new_display = {k: new_quote.get(k) for k in MATERIAL_QUOTE_KEYS}
        if json.dumps(new_display, sort_keys=True, ensure_ascii=False) != json.dumps(
            old_display, sort_keys=True, ensure_ascii=False
        ):
            material_changed = True
        updated["quote"] = new_quote
        updated["asOf"] = new_quote["asOf"]
        updated["source"] = new_quote["source"]

        # 3) 차트: 현재 달 일별 시세(dec_daily) 갱신
        try:
            year, month = int(today["date"][0:4]), int(today["date"][5:7])
        except Exception:  # noqa: BLE001
            year, month = datetime.now(KST).year, datetime.now(KST).month
        rows, herr = fetch_history_month(year, month)
        if herr:
            warnings.append(herr)
        if rows:
            dec_daily = []
            for r in rows:
                # date: YYYY-MM-DD → d: MM.DD (앱 차트 라벨 형식)
                mmdd = r["date"][5:7] + "." + r["date"][8:10]
                dec_daily.append({"d": mmdd, "buy": r["s"], "sell": r["p"]})
            new_chart = dict(base_chart)
            new_chart["dec_daily"] = dec_daily
            new_chart["source_dec"] = (
                "goldpricekorea.com (한국금거래소 순금 24K 1돈 3.75g 일별 살 때/팔 때, "
                f"{rows[0]['date']}~{rows[-1]['date'][5:]}, {len(rows)}영업일)"
            )
            if json.dumps(new_chart, sort_keys=True, ensure_ascii=False) != json.dumps(
                base_chart, sort_keys=True, ensure_ascii=False
            ):
                material_changed = True
            updated["chart"] = new_chart
    else:
        # latest 페이지를 읽지 못한 경우: 국제 시세만으로 quote를 일부 바꾸지 않고 기존 값을 유지한다.
        updated["quote"] = base_quote
        if base_chart:
            updated["chart"] = base_chart

    updated["schema"] = "gold-price-v1"
    meta = dict(existing.get("meta") or {})
    meta["updatedBy"] = "scripts/update_gold_price.py"
    meta["checkedAt"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    if warnings:
        meta["warnings"] = warnings
    else:
        meta.pop("warnings", None)
    meta["sources"] = {
        "quote": "https://goldpricekorea.com/ (한국금거래소 고시, Nuxt payload) — API 키 불필요",
        "chart_dec": "https://goldpricekorea.com/history/pure/{YYYY-MM} 일별 살 때/팔 때",
        "intl": "api.gold-api.com/price/XAU + Yahoo Finance/open.er-api.com/frankfurter.app USD/KRW (선택 보강)",
        "chart_year": "기존 latest.json 값 유지 (KRX 월말 종가, gold-price.kr)",
    }
    updated["meta"] = meta
    return updated, warnings, material_changed


def main() -> int:
    parser = argparse.ArgumentParser(description="Update gold-price-data/latest.json")
    parser.add_argument(
        "--out",
        default=str(Path(__file__).resolve().parent.parent / "latest.json"),
        help="출력 latest.json 경로",
    )
    parser.add_argument("--force", action="store_true", help="변경이 없어도 파일을 다시 쓴다")
    args = parser.parse_args()

    out_path = Path(args.out)
    existing: Dict[str, Any] = {}
    if out_path.exists():
        try:
            existing = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            log(f"[warn] 기존 latest.json 읽기 실패: {exc}")
            existing = {}

    if not existing.get("quote") or not existing.get("chart"):
        log("[error] 기존 latest.json에 quote/chart 기준 데이터가 없습니다. 시드 파일이 필요합니다.")
        return 1

    updated, warnings, material_changed = build_updated_latest(existing)
    for w in warnings:
        log(f"[warn] {w}")

    if not warnings or any("latest 실패" not in w for w in warnings):
        # 최소한 금거래소 시세는 읽었다는 뜻 (또는 경고가 치명적이지 않음)
        pass

    if not material_changed and not args.force and out_path.exists():
        q = updated["quote"]
        log(
            "변경 없음: "
            f"asOf={q.get('asOf')} 24K 살 때 {q.get('buy24'):,} / 팔 때 {q.get('sell24'):,} "
            f"(dec_daily {len(updated.get('chart', {}).get('dec_daily', []))}일)"
        )
        if warnings:
            log("참고 경고: " + " | ".join(warnings))
        return 0

    updated["generatedAt"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    out_path.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    q = updated["quote"]
    log(
        "latest.json 갱신 완료: "
        f"asOf={q.get('asOf')} 24K 살 때 {q.get('buy24'):,} / 팔 때 {q.get('sell24'):,} "
        f"18K {q.get('sell18'):,} 14K {q.get('sell14'):,} "
        f"Pt {q.get('ptBuy'):,}/{q.get('ptSell'):,} Ag {q.get('agBuy'):,}/{q.get('agSell'):,} "
        f"intl1don={q.get('intl1don')} dec_daily={len(updated.get('chart', {}).get('dec_daily', []))}일"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
