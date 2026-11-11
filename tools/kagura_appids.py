#!/usr/bin/env python3
# 用 steamcommunity.com/actions/SearchApps/<name> 按游戏英文名反查 Steam APPID。
# 沙箱里 store.steampowered.com 不通，但 steamcommunity 的这个端点可用。
import difflib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
RAW = HERE / "kagura_raw.json"
OUT = HERE / "kagura_appids.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"


def fetch_json(url: str):
    for attempt in range(3):
        try:
            r = subprocess.run(
                ["curl", "-sS", "--max-time", "25", "-A", UA, url],
                capture_output=True, timeout=30,
            )
            if r.returncode == 0 and r.stdout:
                return json.loads(r.stdout.decode("utf-8", "replace"))
        except Exception as exc:  # noqa
            print(f"    retry {attempt+1}: {exc}", file=sys.stderr, flush=True)
        time.sleep(1 + attempt)
    return None


def norm(s: str) -> str:
    s = (s or "").lower()
    s = s.replace("’", "'").replace("‘", "'")
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", s)
    return " ".join(s.split())


def best_match(term: str, items: list):
    """返回 (appid, name, 置信度)。items: [{'appid','name'}, ...]"""
    if not items:
        return None
    nt = norm(term)
    scored = []
    for it in items:
        name = str(it.get("name", ""))
        appid = str(it.get("appid", ""))
        nn = norm(name)
        if not nn or not appid.isdigit():
            continue
        if nn == nt:
            score = 1.0
        elif nt and (nt in nn or nn in nt):
            # 短查询词的子串命中极易误配（如 "Leviathan" 命中
            # "Leviathan ~A Survival RPG~"）。仅当两者长度接近才可信。
            if abs(len(nn) - len(nt)) <= 6:
                score = 0.92
            else:
                score = 0.55
        else:
            score = difflib.SequenceMatcher(None, nt, nn).ratio()
        scored.append((score, appid, name))
    if not scored:
        return None
    scored.sort(reverse=True)
    score, appid, name = scored[0]
    if score >= 0.95:
        return appid, name, "exact"
    if score >= 0.88:
        return appid, name, "fuzzy"
    return appid, name, "low"


def main():
    games = json.loads(RAW.read_text(encoding="utf-8"))
    print(f"input games: {len(games)}", flush=True)
    results = []
    for i, g in enumerate(games, 1):
        en = (g.get("title_en") or "").strip()
        cn = (g.get("title_cn") or "").strip()
        queries = [q for q in (en, cn) if q]
        picked = None
        for q in queries:
            url = "https://steamcommunity.com/actions/SearchApps/" + quote(q)
            items = fetch_json(url)
            m = best_match(q, items) if isinstance(items, list) else None
            if m and m[2] in ("exact", "fuzzy"):
                picked = m
                break
            time.sleep(0.25)
        if picked:
            appid, steam_name, conf = picked
        else:
            appid, steam_name, conf = None, "", "none"
        out = dict(g)
        out.update({"appid": appid, "steam_name": steam_name, "confidence": conf})
        results.append(out)
        flag = {None: "MISS", "exact": "OK  ", "fuzzy": "FUZZ", "low": "LOW ", "none": "MISS"}[conf]
        print(f"[{i:3}/{len(games)}] {flag} {appid or '-':<9} {cn[:22]:<24} <- {en[:30]}", flush=True)
        time.sleep(0.2)

    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    n_ok = sum(1 for r in results if r["confidence"] == "exact")
    n_fz = sum(1 for r in results if r["confidence"] == "fuzzy")
    n_ms = sum(1 for r in results if r["confidence"] in ("none", "low"))
    print(f"\nDONE -> {OUT}  exact={n_ok} fuzzy={n_fz} miss={n_ms}", flush=True)


if __name__ == "__main__":
    main()
