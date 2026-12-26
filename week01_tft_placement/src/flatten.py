"""
data/tft.db 의 경기 원본(matches 테이블) → 분석용 표 3개로 펼친다.
같은 DB에 players / units / traits 테이블로 저장하고, CSV로도 내보낸다.

  players : 한 경기의 플레이어 1명 = 1행 (순위, 레벨, 골드 등)
  units   : 플레이어가 마지막 보드에 올린 유닛 1개 = 1행 (성급, 코스트, 아이템)
  traits  : 플레이어가 활성화한 특성 1개 = 1행 (특성 단계)

열 이름과 뜻은 docs/데이터_사전.pdf 참고.

사용법: python src/flatten.py              # 저장된 경기 전부
       python src/flatten.py --set 19     # 세트 19 경기만
"""
import argparse
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "tft.db"
OUT_DIR = BASE_DIR / "data" / "processed"
KST = timezone(timedelta(hours=9))
RANKED_QUEUE = 1100  # 랭크 게임


def clean_name(raw: str) -> str:
    """'DA_Olaf19' → 'Olaf', 'DA_19_Ahri' → 'Ahri', 'DA_Juggernaut19_Emblem' → 'Juggernaut_Emblem'"""
    s = raw[3:] if raw.startswith("DA_") else raw
    s = s.replace("19", "")
    return re.sub(r"_+", "_", s).strip("_")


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

    for match_id, raw in con.execute(sql, params).fetchall():
        info = json.loads(raw).get("info", {})
        if info.get("queue_id") != RANKED_QUEUE:
            continue
        game_time = datetime.fromtimestamp(info.get("game_datetime", 0) / 1000, KST).strftime("%Y-%m-%d %H:%M")

        for p in info.get("participants", []):
            key = {"match_id": match_id, "player_id": p.get("puuid")}
            rank = p.get("placement")
            players.append({
                **key,
                "game_time": game_time,
                "season": info.get("tft_set_number"),
                "rank": rank,
                "is_top4": int(rank <= 4),
                "level": p.get("level"),
                "last_round": p.get("last_round"),
                "gold_left": p.get("gold_left"),
                "survive_min": round(p.get("time_eliminated", 0) / 60, 1),
                "unit_count": len(p.get("units", [])),
                "trait_count": sum(1 for t in p.get("traits", []) if t.get("tier_current", 0) > 0),
            })
            for u in p.get("units", []):
                items = [clean_name(i) for i in u.get("itemNames", [])]
                units.append({
                    **key,
                    "rank": rank,
                    "unit_name": clean_name(u.get("character_id", "")),
                    "star": u.get("tier"),
                    "cost": u.get("rarity", 0) + 1,
                    "item_count": len(items),
                    "items": "|".join(items),
                })
            for t in p.get("traits", []):
                if t.get("tier_current", 0) > 0:
                    traits.append({
                        **key,
                        "rank": rank,
                        "trait_name": clean_name(t.get("name", "")),
                        "unit_count": t.get("num_units"),
                        "trait_level": t.get("tier_current"),
                        "trait_max_level": t.get("tier_total"),
                        "color_grade": t.get("style"),
                    })

    # 예전 이름으로 만든 표·파일 정리
    con.execute("DROP TABLE IF EXISTS participants")
    (OUT_DIR / "participants.csv").unlink(missing_ok=True)

    for name, rows in [("players", players), ("units", units), ("traits", traits)]:
        df = pd.DataFrame(rows)
        df.to_csv(OUT_DIR / f"{name}.csv", index=False, encoding="utf-8-sig")
        df.to_sql(name, con, if_exists="replace", index=False)
        print(f"{name}: {len(df):,}행")
    con.commit()
    con.close()


if __name__ == "__main__":
    main()
