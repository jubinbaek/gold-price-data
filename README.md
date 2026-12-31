# gold-price-data — 금 시세 확인 자동 갱신 JSON

토스 미니앱 **금 시세 확인**(appName `gold-price-check`)이 읽는 실시간 시세 JSON 저장소입니다.

- 앱이 읽는 주소: **https://jubinbaek.github.io/gold-price-data/latest.json**
- 앱은 시작 시 · 앱으로 되돌아올 때(최소 60초 간격) · 켜 둔 동안 5분마다 `latest.json?t=<timestamp>` 를 `cache: 'no-store'` 로 조용히 확인합니다. 실패·오프라인·404여도 앱에 내장된 시세/마지막 캐시 시세를 그대로 보여 주고 에러를 내지 않습니다.
- 따라서 이 저장소의 `latest.json` 만 바뀌면 **토스 미니앱 재검수 없이** 앱 시세가 바로바로 반영됩니다.

## 파일

| 파일 | 역할 |
|---|---|
| `latest.json` | 앱이 읽는 시세·차트 데이터 (`schema: gold-price-v1`, `quote` + `chart`) |
| `scripts/update_gold_price.py` | 무료·무키 공개 소스에서 시세를 읽어 `latest.json` 을 갱신하는 스크립트 (Python 3 표준 라이브러리만 사용) |
| `.github/workflows/update-gold-price.yml` | 매시간 정각(`0 * * * *` UTC) + 수동 실행(`workflow_dispatch`)으로 스크립트를 돌리고 바뀐 내용을 커밋·푸시 |

## 데이터 출처

| 값 | 출처 | 키 필요 |
|---|---|---|
| 24K/18K/14K/백금/은 살 때·팔 때, 고시 시각(`asOf`) | `https://goldpricekorea.com/` (한국금거래소 고시, 페이지의 `__NUXT_DATA__` payload) | 불필요 |
| `dec_daily` (1개월 차트 일별 살 때/팔 때) | `https://goldpricekorea.com/history/pure/YYYY-MM` | 불필요 |
| `intl1don` (국제 금 현물 원화 환산, 화면 미표시 참고값) | `https://api.gold-api.com/price/XAU` × 원/달러(Yahoo Finance → open.er-api.com → frankfurter.app 순서) | 불필요 |
| `year_monthly`, `highlights_2026` (1년 차트) | 기존 `latest.json` 값 유지 (KRX 월말 종가, `gold-price.kr`) | — |

- 네트워크 실패·형식 오류가 나면 해당 값은 **기존 `latest.json` 값을 그대로 유지**합니다. 값을 지어내지 않습니다.
- 시세·차트에 실질 변경이 없으면 파일을 다시 쓰지 않아 불필요한 커밋이 생기지 않습니다.

## 최초 1회 설정 (저장소 생성·Pages 켜기)

Pickle GitHub App 에는 저장소 생성(`administration`)·Pages 설정 권한이 없어서 아래 두 가지는 GitHub 화면에서 직접 해야 합니다.

1. **빈 공개 저장소 만들기**: https://github.com/new → Repository name `gold-price-data` → **Public** → Create repository
   (README/.gitignore 없이 빈 저장소로 만든 뒤 아래 명령으로 이 폴더를 푸시)
2. **GitHub Pages 켜기**: 저장소 → Settings → Pages → Build and deployment → Source `Deploy from a branch` → Branch `main` / `/(root)` → Save
3. 잠시 뒤 https://jubinbaek.github.io/gold-price-data/latest.json 이 HTTP 200 으로 열리면 끝. 앱을 다시 열면 자동으로 이 JSON 을 읽습니다.
   그 다음부터는 GitHub Actions(`Update gold price JSON`)가 매시간 `latest.json` 을 갱신합니다.
   (Actions 탭에서 `Run workflow` 로 바로 한 번 돌려 볼 수도 있습니다.)

### 이 폴더를 저장소에 올리는 명령

```bash
cd /workspace/gold-price-data
git remote add origin https://github.com/jubinbaek/gold-price-data.git   # 이미 있으면 생략
git push -u origin main
```

## 수동으로 한 번 갱신해 보기

```bash
python3 scripts/update_gold_price.py --out latest.json
# 변경이 없어도 강제로 다시 쓰려면: --force
```

## latest.json 구조 (앱과의 약속)

```json
{
  "schema": "gold-price-v1",
  "generatedAt": "2026-12-31T13:22:00Z",
  "asOf": "2026-12-31 13:08",
  "source": "한국금거래소 고시",
  "quote": {
    "asOf": "2026-12-31 13:08",
    "source": "한국금거래소 고시",
    "buy24": 674000, "buy24Diff": 2000, "buy24Pct": 0.3,
    "sell24": 603000, "sell24Diff": 0, "sell24Pct": 0,
    "buy1g": 179733, "sell1g": 160800,
    "sell18": 443300, "sell18Pct": 0, "sell14": 343800, "sell14Pct": 0,
    "ptBuy": 267000, "ptBuyPct": 2.3, "ptSell": 217000, "ptSellPct": 2.84,
    "agBuy": 7500, "agBuyPct": 0.94, "agSell": 6410, "agSellPct": 0.94
  },
  "chart": {
    "source_dec": "goldpricekorea.com (한국금거래소 순금 24K 1돈 3.75g 일별 살 때/팔 때, ...)",
    "dec_daily": [{ "d": "12.31", "buy": 674000, "sell": 603000 }],
    "source_year": "gold-price.kr (KRX 금시장 순금 1g 월말 종가 × 3.75, 2026년 1~12월)",
    "year_monthly": [{ "m": "1월", "krx1g": 253000, "krx1don": 948750 }],
    "highlights_2026": {}
  },
  "meta": { "sources": {}, "warnings": [] }
}
```

- 앱은 `quote` 에 필수 값(`buy24, sell24, sell18, sell14, ptBuy, ptSell, agBuy, agSell`)이 양수인지, `chart.dec_daily` 각 항목에 `d/buy/sell` 이 있는지 검증한 뒤에만 반영합니다. 형식이 어긋나면 조용히 무시하고 기존 값을 유지합니다.
- `chart` 의 `year_monthly`·`highlights_2026` 은 스크립트가 건드리지 않으므로 그대로 보존됩니다.
