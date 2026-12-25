"""
data/tft.db 의 경기 원본(matches 테이블) → 분석용 표 3개로 펼친다.
같은 DB에 participants / units / traits 테이블로 저장하고, CSV로도 내보낸다.

  data/processed/participants.csv : 경기 x 플레이어 1행 (순위, 레벨, 골드, 딜량 등)
  data/processed/units.csv        : 플레이어가 마지막 보드에 올린 유닛 1행 (성급, 아이템)
  data/processed/traits.csv       : 플레이어가 활성화한 특성 1행 (단계)

사용법: python src/flatten.py              # 저장된 경기 전부
       python src/flatten.py --set 19     # 세트 19 경기만
"""
import argparse
import json
import sqlite3
from pathlib import Path

import pandas as pd

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "tft.db"
OUT_DIR = BASE_DIR / "data" / "processed"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", type=int, default=None, help="이 세트 번호의 경기만 사용")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    players, units, traits = [], [], []

    sql, params = "SELECT match_id, raw_json FROM matches", ()
    if args.set:
        sql, params = sql + " WHERE set_number = ?", (args.set,)
    for mid, raw in con.execute(sql, params):
        m = json.loads(raw)
        info = m.get("info", {})
        if info.get("queue_id") not in (1100, None):  # 1100 = 랭크 게임
            continue

        for p in info.get("participants", []):
            key = {"match_id": mid, "puuid": p.get("puuid")}
            players.append({
                **key,
                "game_datetime": info.get("game_datetime"),
                "game_version": info.get("game_version"),
                "set_number": info.get("tft_set_number"),
                "placement": p.get("placement"),
                "top4": int(p.get("placement", 9) <= 4),
                "level": p.get("level"),
                "last_round": p.get("last_round"),
                "gold_left": p.get("gold_left"),
                "players_eliminated": p.get("players_eliminated"),
                "damage_to_players": p.get("total_damage_to_players"),
                "time_eliminated": p.get("time_eliminated"),
                "n_units": len(p.get("units", [])),
                "n_active_traits": sum(1 for t in p.get("traits", []) if t.get("tier_current", 0) > 0),
            })
            for u in p.get("units", []):
                items = u.get("itemNames", [])
                units.append({
                    **key,
                    "placement": p.get("placement"),
                    "unit": u.get("character_id"),
                    "star": u.get("tier"),
                    "rarity": u.get("rarity"),
                    "n_items": len(items),
                    "items": "|".join(items),
                })
            for t in p.get("traits", []):
                if t.get("tier_current", 0) > 0:
                    traits.append({
                        **key,
                        "placement": p.get("placement"),
                        "trait": t.get("name"),
                        "num_units": t.get("num_units"),
                        "tier_current": t.get("tier_current"),
                        "tier_total": t.get("tier_total"),
                        "style": t.get("style"),
                    })

    for name, rows in [("participants", players), ("units", units), ("traits", traits)]:
        df = pd.DataFrame(rows)
        df.to_csv(OUT_DIR / f"{name}.csv", index=False, encoding="utf-8-sig")
        df.to_sql(name, con, if_exists="replace", index=False)
        print(f"{name}: {len(df):,}행")
    con.close()


if __name__ == "__main__":
    main()
