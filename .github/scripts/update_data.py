#!/usr/bin/env python3
"""Football LAB から J2 の試合結果・日程、順位表、データ分析を取り込み、index.html を更新する。

GitHub Actions（.github/workflows/update-data.yml）から週1回実行する。
取り込んだ値が想定どおりの形でなければ何も書き換えずに失敗終了する（壊れたデータで公開しないため）。
シーズンが変わったら SEASON の値を書き換える。
"""
import datetime
import json
import re
import sys
import time
import unicodedata
import urllib.request

SEASON = {
    "year": 2026,            # Football LAB の year パラメータ（2026/27 シーズン）
    "league": "j2",
    "raw": "RAW_2627",       # index.html の日程配列
    "analysis": "2026-27",   # ANALYSIS のキー
    "standings": "j2",       # STANDINGS のキー
    "team": "send",          # ベガルタ仙台のチームコード
}
BASE = "https://www.football-lab.jp"
UA = "Mozilla/5.0 (compatible; sansenchou-updater)"
PATH = "index.html"
DOW = "月火水木金土日"


def fetch(url):
    last = None
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"fetch failed: {url}: {last}")


def text(cell):
    return re.sub(r"<[^>]+>", "", cell).strip()


def num(s):
    s = text(s).replace("%", "").replace(",", "").strip()
    v = float(s)
    return int(v) if re.fullmatch(r"-?\d+", s) else v


def team_tables(html):
    """チーム名の列（tName）を持つ表だけを、行ごとのセル一覧で返す"""
    out = []
    for t in re.findall(r"<table.*?</table>", html, re.S):
        body = t.split("<tbody>")[-1]
        rows = []
        for r in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S):
            if 'class="tName"' not in r:
                continue
            m = re.search(r'<span class="sp">(.*?)</span>', r, re.S)
            name = unicodedata.normalize("NFKC", text(m.group(1))) if m else None
            cells = re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)
            i = next(k for k, c in enumerate(re.findall(r"<td([^>]*)>", r)) if "tName" in c)
            rows.append((name, cells[i + 1:]))
        if rows:
            out.append(rows)
    return out


def check(rows, n=20):
    if len(rows) != n or any(not r[0] for r in rows):
        raise ValueError(f"unexpected table shape: {len(rows)} rows")


def standings(year, league):
    html = fetch(f"{BASE}/summary/team_ranking/{league}?year={year}")
    rows = team_tables(html)[0]
    check(rows)
    out = []
    for rank, (name, c) in enumerate(rows, 1):
        pts, played, w, d, l, gf, ga, gd = [num(x) for x in c[:8]]
        out.append([rank, name, pts, played, w, d, l, gf, ga, gd])
    return out


def analysis(year, league):
    url = f"{BASE}/summary/team_ranking/{league}?year={year}&data="
    exp = team_tables(fetch(url + "expected"))
    ch = team_tables(fetch(url + "chance"))
    kg = team_tables(fetch(url + "kagi"))
    for t in (exp[0], exp[1], ch[0], ch[1], kg[0]):
        check(t)
    xg = [[n] + [num(x) for x in c[:4]] for n, c in exp[0]]
    xga = [[n] + [num(x) for x in c[:4]] for n, c in exp[1]]
    # chance 表は「値, (順位)」が交互に並ぶので値だけを取る
    att = [[n] + [num(c[i]) for i in (0, 2, 4, 6, 8)] for n, c in ch[0]]
    dfn = [[n] + [num(c[i]) for i in (0, 2, 4, 6, 8)] for n, c in ch[1]]
    agi = [[n] + [num(x) for x in c[:4]] for n, c in kg[0]]
    return {"xg": xg, "xga": xga, "agi": agi, "att": att, "def": dfn}


def matches(team):
    html = fetch(f"{BASE}/{team}/match/?year={SEASON['year']}")
    tb = html[html.find("<tbody>"):html.find("</tbody>")]
    out = {}
    for r in re.findall(r"<tr>(.*?)</tr>", tb, re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)
        d = re.search(r'data-order="(\d{8})"', r)
        if len(cells) < 6 or not d:
            continue
        rnd = text(cells[0])
        if not rnd.isdigit():
            continue
        ymd = datetime.date(int(d.group(1)[:4]), int(d.group(1)[4:6]), int(d.group(1)[6:]))
        sc = re.fullmatch(r"(\d+)-(\d+)", text(cells[4]))
        out["%02d" % int(rnd)] = {
            "year": ymd.year, "date": f"{ymd.month}/{ymd.day}", "dow": DOW[ymd.weekday()],
            "result": (int(sc.group(1)), int(sc.group(2))) if sc else None,
        }
    if len(out) < 30:
        raise ValueError(f"unexpected match list: {len(out)} rows")
    return out


def replace_json_line(s, prefix, update):
    i = s.index(prefix)
    j = s.index("\n", i)
    line = s[i:j]
    obj = json.loads(line[len(prefix):].rstrip().rstrip(";"))
    changed = update(obj)
    if not changed:
        return s, False
    new = prefix + json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + ";"
    return s[:i] + new + s[j:], True


def main():
    s = open(PATH, encoding="utf-8").read()
    jst = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=9)
    upd = f"{jst.year}.{jst.month}.{jst.day}"
    changes = []

    st = standings(SEASON["year"], SEASON["league"])

    def up_st(o):
        cur = o[SEASON["standings"]]
        if cur["rows"] == st:
            return False
        cur["rows"], cur["upd"] = st, upd
        return True
    s, ch = replace_json_line(s, "this.STANDINGS = ", up_st)
    if ch:
        changes.append("順位表")

    an = analysis(SEASON["year"], SEASON["league"])

    def up_an(o):
        cur = o[SEASON["analysis"]]
        if all(cur.get(k) == v for k, v in an.items()):
            return False
        cur.update(an)
        cur["upd"] = upd
        return True
    s, ch = replace_json_line(s, "this.ANALYSIS = ", up_an)
    if ch:
        changes.append("データ分析")

    ms = matches(SEASON["team"])
    i = s.index(f"this.{SEASON['raw']} = [")
    j = s.index("];", i)
    block = s[i:j]
    n_res = 0

    def fix(m):
        nonlocal n_res
        line = m.group(0)
        rnd = re.search(r'round:"(\d+)"', line).group(1)
        info = ms.get(rnd)
        if not info:
            return line
        cur = re.search(r'date:"([^"]*)",year:(\d+)', line)
        new = line
        # 日付が変わったときだけ書き換える（「火・祝」などの祝日表記を残すため）
        if cur and (cur.group(1) != info["date"] or int(cur.group(2)) != info["year"]):
            new = re.sub(r'date:"[^"]*",year:\d+,dow:"[^"]*"',
                         f'date:"{info["date"]}",year:{info["year"]},dow:"{info["dow"]}"', line)
        if info["result"] and "result:" not in new:
            gf, ga = info["result"]
            new = re.sub(r"\}(,?)\s*$", f",result:{{gf:{gf},ga:{ga}}}}}\\1", new)
            n_res += 1
        elif info["result"]:
            gf, ga = info["result"]
            new2 = re.sub(r"result:\{gf:\d+,ga:\d+", f"result:{{gf:{gf},ga:{ga}", new)
            new = new2
        return new
    nb = re.sub(r'\{comp:"J2",round:"\d+".*', fix, block)
    if nb != block:
        s = s[:i] + nb + s[j:]
        changes.append(f"試合日程・結果（新しい結果 {n_res} 件）")

    if not changes:
        print("no changes")
        return
    open(PATH, "w", encoding="utf-8").write(s)
    print("updated: " + "、".join(changes))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
