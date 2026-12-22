#!/usr/bin/env python3
"""Reads the league pages on lig.co.il and writes site/data/data.json.

  python scripts/update.py                  read the live site
  python scripts/update.py --offline DIR    read DIR/league.html and DIR/results.html

If the pages do not look the way this script expects, it exits with an error
and leaves the existing data.json untouched, so the app keeps its last good data.
"""
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import requests
from bs4 import BeautifulSoup

LEAGUE_ID = 47
TEAM_ID = 873  # הפועל באר שבע 1
BASE = "https://www.lig.co.il"
ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data.json"
MANUAL = ROOT / "manual.json"
INDEX = ROOT / "index.html"
START, END = "/*SNAPSHOT_START*/", "/*SNAPSHOT_END*/"
TEAM_LINK = 'a[href*="leagueTeams.aspx"]'


class ParseError(Exception):
    pass


def fetch(page):
    r = requests.get(
        f"{BASE}/{page}?l={LEAGUE_ID}",
        headers={"User-Agent": "Mozilla/5.0 (hapoel-bs1-app)"},
        timeout=30,
    )
    r.raise_for_status()
    r.encoding = "utf-8"
    return BeautifulSoup(r.text, "html.parser")


def team_id(a):
    m = re.search(r"[?&]t=(\d+)", a.get("href", ""))
    return int(m.group(1)) if m else 0


def parse_names(soup):
    """team id -> full team name (from the standings page)."""
    names = {}
    for a in soup.select(TEAM_LINK):
        tid, text = team_id(a), a.get_text(strip=True)
        if tid and text:
            names.setdefault(tid, text)
    return names


def parse_games(soup):
    """Every row of the schedule page that holds two team links is one game.
    Cell order in a row: date, time, score of team A, team A, "-", team B, score of team B."""
    games, rnd = [], None
    for tr in soup.find_all("tr"):
        cells = tr.find_all(["td", "th"])
        text = " ".join(c.get_text(" ", strip=True) for c in cells)
        link_idx = [i for i, c in enumerate(cells)
                    if any(team_id(a) for a in c.select(TEAM_LINK))]
        if len(link_idx) < 2:
            m = re.search(r"מחזור\s*(\d+)", text)
            if m:
                rnd = int(m.group(1))
            continue
        d = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", text)
        if not d or rnd is None:
            raise ParseError(f"game row without date or round: {text[:80]}")
        rest = text[d.end():]
        t = re.search(r"\b(\d{1,2})\D(\d{2})\b", rest)
        i1, i2 = link_idx[0], link_idx[-1]
        sa = cells[i1 - 1].get_text(strip=True) if i1 > 0 else ""
        sb = cells[i2 + 1].get_text(strip=True) if i2 + 1 < len(cells) else ""
        played = sa.isdigit() and sb.isdigit()
        games.append({
            "round": rnd,
            "date": f"{d.group(3)}-{int(d.group(2)):02d}-{int(d.group(1)):02d}",
            "time": f"{int(t.group(1)):02d}:{t.group(2)}" if t else "",
            "a": team_id(cells[i1].select_one(TEAM_LINK)),
            "b": team_id(cells[i2].select_one(TEAM_LINK)),
            "sa": int(sa) if played else None,
            "sb": int(sb) if played else None,
        })
    return games


def apply_manual(games):
    """manual.json fills in a result of OUR team only while the league site has none.
    Once the site shows a score, the site wins."""
    try:
        items = json.loads(MANUAL.read_text("utf-8")).get("games", [])
    except FileNotFoundError:
        return
    for it in items:
        for g in games:
            if g["round"] == it["round"] and TEAM_ID in (g["a"], g["b"]) and g["sa"] is None:
                if g["a"] == TEAM_ID:
                    g["sa"], g["sb"] = it["gf"], it["ga"]
                else:
                    g["sb"], g["sa"] = it["gf"], it["ga"]


def validate(names, games):
    if len(names) < 8:
        raise ParseError(f"only {len(names)} teams found on the standings page")
    if len(games) < 8:
        raise ParseError(f"only {len(games)} games found on the schedule page")
    if not any(TEAM_ID in (g["a"], g["b"]) for g in games):
        raise ParseError("no games for our team")
    if all(g["sa"] is None for g in games):
        raise ParseError("no results found at all")
    unknown = {g[k] for g in games for k in ("a", "b")} - set(names)
    if unknown:
        raise ParseError(f"team ids without a name: {sorted(unknown)}")


def standings(names, games):
    """2 points for a win, 1 for a draw; sorted by points, goal difference, goals scored."""
    rows = {t: {"id": t, "name": n, "p": 0, "w": 0, "d": 0, "l": 0, "gf": 0, "ga": 0, "pts": 0}
            for t, n in names.items()}
    for g in games:
        if g["sa"] is None:
            continue
        for t, gf, ga in ((g["a"], g["sa"], g["sb"]), (g["b"], g["sb"], g["sa"])):
            r = rows[t]
            r["p"] += 1
            r["gf"] += gf
            r["ga"] += ga
            if gf > ga:
                r["w"] += 1
                r["pts"] += 2
            elif gf == ga:
                r["d"] += 1
                r["pts"] += 1
            else:
                r["l"] += 1
    return sorted(rows.values(),
                  key=lambda r: (-r["pts"], -(r["gf"] - r["ga"]), -r["gf"], r["name"]))


def build(names, games):
    mine = []
    for g in sorted((g for g in games if TEAM_ID in (g["a"], g["b"])),
                    key=lambda g: (g["date"], g["time"])):
        ours_first = g["a"] == TEAM_ID
        opp = g["b"] if ours_first else g["a"]
        gf, ga = (g["sa"], g["sb"]) if ours_first else (g["sb"], g["sa"])
        mine.append({"round": g["round"], "date": g["date"], "time": g["time"],
                     "opp": names[opp], "gf": gf, "ga": ga})
    others = [{"round": g["round"], "date": g["date"], "time": g["time"],
               "a": names[g["a"]], "b": names[g["b"]], "sa": g["sa"], "sb": g["sb"]}
              for g in sorted(games, key=lambda g: (g["round"], g["date"], g["time"]))
              if TEAM_ID not in (g["a"], g["b"])]
    return {
        "updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "teamId": TEAM_ID,
        "team": names[TEAM_ID],
        "table": standings(names, games),
        "games": mine,
        "others": others,
    }


def embed(data):
    """Write the data into index.html, so the page shows it even with no connection at all.
    Returns True when the file changed. Raises ValueError if the markers are missing."""
    html = INDEX.read_text("utf-8")
    a, b = html.index(START), html.index(END)
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    new = html[:a] + START + "\nconst SNAPSHOT = " + blob + ";\n" + html[b:]
    if new == html:
        return False
    INDEX.write_text(new, "utf-8")
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", metavar="DIR")
    args = ap.parse_args()
    try:
        if args.offline:
            d = Path(args.offline)
            league = BeautifulSoup((d / "league.html").read_text("utf-8"), "html.parser")
            results = BeautifulSoup((d / "results.html").read_text("utf-8"), "html.parser")
        else:
            league, results = fetch("league.aspx"), fetch("leagueResults.aspx")
        names = parse_names(league)
        games = parse_games(results)
        apply_manual(games)
        validate(names, games)
    except (ParseError, requests.RequestException, OSError) as e:
        sys.exit(f"update failed, data.json left untouched: {e}")

    data = build(names, games)
    old = json.loads(OUT.read_text("utf-8")) if OUT.exists() else {}
    same = {k: v for k, v in old.items() if k != "updated"} == {k: v for k, v in data.items() if k != "updated"}
    if same:
        data = old
        print("data unchanged")
    else:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", "utf-8")
        print(f"data updated: {len(data['games'])} games for our team, {len(data['table'])} teams in the table")
    try:
        print("index.html snapshot refreshed" if embed(data) else "index.html snapshot already current")
    except ValueError:
        sys.exit("snapshot markers not found in index.html")


if __name__ == "__main__":
    main()
