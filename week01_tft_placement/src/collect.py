"""
Riot 공식 API로 TFT 한국 서버 마스터 이상 유저의 랭크 경기를 수집한다.

흐름
  1) tft-league-v1 : 챌린저 / 그랜드마스터 / 마스터 유저 목록(puuid)
  2) tft-match-v1  : 유저별 최근 경기 ID 목록
  3) tft-match-v1  : 경기 상세 → data/tft.db (SQLite 파일 1개)의 matches 테이블에 저장

사용법
  python src/collect.py                       # 전체 (마스터 포함, 오래 걸림)
  python src/collect.py --tiers challenger grandmaster --matches 20
  python src/collect.py --max-players 50      # 테스트용 소량 수집
  python src/collect.py --tiers challenger grandmaster --matches 40 --since 2026-12-01 --target 10000
                                              # 12/1 이후 경기만, 새 경기 1만 개 받으면 종료

중간에 끊겨도 다시 실행하면 이미 받은 경기는 건너뛴다.
API 키는 이 폴더의 .env 파일에 RIOT_API_KEY=... 로 넣는다. (.env는 GitHub에 올라가지 않음)
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import sqlite3

import requests

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "tft.db"
PLATFORM = "https://kr.api.riotgames.com"     # 한국 서버 (league)
REGION = "https://asia.api.riotgames.com"     # 경기 기록은 지역 단위 라우팅 (KR → asia)

# 개발용 키 제한: 1초 20회, 2분 100회 → 요청마다 1.25초 쉬면 안전
REQUEST_INTERVAL = 1.25


def load_api_key() -> str:
    key = os.environ.get("RIOT_API_KEY")
    env_path = BASE_DIR / ".env"
    if not key and env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("RIOT_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        sys.exit("RIOT_API_KEY가 없습니다. .env 파일에 RIOT_API_KEY=RGAPI-... 를 넣어 주세요.")
    return key


class RiotClient:
    def __init__(self, key: str):
        self.session = requests.Session()
        self.session.headers["X-Riot-Token"] = key
        self.last_call = 0.0

    def get(self, url: str, params=None):
        for attempt in range(5):
            wait = REQUEST_INTERVAL - (time.time() - self.last_call)
            if wait > 0:
                time.sleep(wait)
            self.last_call = time.time()
            res = self.session.get(url, params=params, timeout=15)

            if res.status_code == 200:
                return res.json()
            if res.status_code == 429:  # 요청 한도 초과 → 안내된 시간만큼 대기
                retry = int(res.headers.get("Retry-After", 10))
                print(f"  요청 한도 초과, {retry}초 대기")
                time.sleep(retry)
                continue
            if res.status_code in (401, 403):
                sys.exit("API 키가 만료됐거나 잘못됐습니다. 개발자 포털에서 키를 다시 발급해 .env를 고쳐 주세요.")
            if res.status_code == 404:
                return None
            if res.status_code >= 500:  # Riot 서버 일시 오류 → 잠시 후 재시도
                time.sleep(5 * (attempt + 1))
                continue
            print(f"  응답 오류 {res.status_code}: {url}")
            return None
        return None


def get_players(client: RiotClient, tiers):
    puuids = []
    for tier in tiers:
        data = client.get(f"{PLATFORM}/tft/league/v1/{tier}", params={"queue": "RANKED_TFT"})
        entries = (data or {}).get("entries", [])
        for e in entries:
            puuid = e.get("puuid")
            if not puuid and e.get("summonerId"):  # 예전 응답 형식 대비
                s = client.get(f"{PLATFORM}/tft/summoner/v1/summoners/{e['summonerId']}")
                puuid = (s or {}).get("puuid")
            if puuid:
                puuids.append(puuid)
        print(f"{tier}: {len(entries)}명")
    return list(dict.fromkeys(puuids))


def open_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("""
        CREATE TABLE IF NOT EXISTS matches (
            match_id      TEXT PRIMARY KEY,
            game_datetime INTEGER,
            game_version  TEXT,
            set_number    INTEGER,
            raw_json      TEXT
        )""")
    return con


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tiers", nargs="+", default=["challenger", "grandmaster", "master"],
                        choices=["challenger", "grandmaster", "master"])
    parser.add_argument("--matches", type=int, default=20, help="유저당 최근 경기 수")
    parser.add_argument("--max-players", type=int, default=None, help="테스트용 유저 수 제한")
    parser.add_argument("--since", default=None, help="이 날짜(YYYY-MM-DD) 이후 경기만 (이번 시즌 시작일 등)")
    parser.add_argument("--target", type=int, default=None, help="새로 받을 경기 수 상한 (도달하면 종료)")
    args = parser.parse_args()

    con = open_db()
    client = RiotClient(load_api_key())

    print("1) 유저 목록 수집")
    puuids = get_players(client, args.tiers)
    if args.max_players:
        puuids = puuids[: args.max_players]
    print(f"   대상 유저 {len(puuids)}명")

    print("2) 경기 ID 수집")
    params = {"count": args.matches}
    if args.since:
        params["startTime"] = int(datetime.strptime(args.since, "%Y-%m-%d").timestamp())
    match_ids = []
    for i, puuid in enumerate(puuids, 1):
        ids = client.get(f"{REGION}/tft/match/v1/matches/by-puuid/{puuid}/ids",
                         params=params) or []
        match_ids.extend(ids)
        if i % 20 == 0:
            print(f"   {i}/{len(puuids)}명 완료")
    match_ids = list(dict.fromkeys(match_ids))
    saved = {r[0] for r in con.execute("SELECT match_id FROM matches")}
    todo = [m for m in match_ids if m not in saved]
    if args.target:
        todo = todo[: args.target]
    print(f"   경기 {len(match_ids)}개 (새로 받을 경기 {len(todo)}개, 예상 약 {len(todo) * REQUEST_INTERVAL / 60:.0f}분)")

    print("3) 경기 상세 수집")
    for i, mid in enumerate(todo, 1):
        match = client.get(f"{REGION}/tft/match/v1/matches/{mid}")
        if match:
            info = match.get("info", {})
            con.execute("INSERT OR IGNORE INTO matches VALUES (?, ?, ?, ?, ?)",
                        (mid, info.get("game_datetime"), info.get("game_version"),
                         info.get("tft_set_number"), json.dumps(match, ensure_ascii=False)))
            con.commit()
        if i % 50 == 0:
            print(f"   {i}/{len(todo)}개 저장  ({datetime.now():%H:%M})")
    total = con.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
    print(f"완료: {DB_PATH} (저장된 경기 총 {total:,}개)")


if __name__ == "__main__":
    main()
