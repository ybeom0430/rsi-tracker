# RSI 다이버전스 존 트래커

코스피·S&P500 종목의 RSI 지표 두 가지를 추적하고 얼마나 맞는지 검증하는 정적 웹페이지입니다.

- ① 일반 RSI 다이버전스 (트레이딩뷰 기본 RSI Divergence와 같은 설정)
- ② 트레이딩뷰 "RSI Based Automatic Supply and Demand" 수급존
- ③ 두 지표에 동시에 잡힌 종목

## 구성
- `index.html`, `d3.min.js`: 페이지 (빌드 과정 없음, Cloudflare Pages가 그대로 배포)
- `data/*.json`: 페이지가 읽는 데이터
- `scripts/update_daily.py`: 장 마감 뒤 매일 실행. 종가로 다시 계산해 `data/`를 갱신 (검증 기록 `log.json`, `sd_log.json`은 이어서 쌓임)
- `scripts/update_intraday.py`: 코스피 장중 매시 실행. `data/sd_intraday.json`(잠정 신호)만 갱신

## 직접 실행
```
pip install -r requirements.txt
python scripts/update_daily.py
python scripts/update_intraday.py
```
