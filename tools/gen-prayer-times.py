#!/usr/bin/env python3
"""Generate the prayer-times data inside index.html.

Adhan times are calculated (ISNA: Fajr 15 deg, Isha 15 deg, Hanafi Asr) for
Eastvale from config/settings.json. Iqamah times are set by the masjid in
config/iqamah-schedule.csv. Output:
  index.html                  the display page, with its data block replaced
  times/prayer-times.csv      every day, readable in any spreadsheet

Usage:
  tools/gen-prayer-times.py --start 2026-11-01 --days 365
  tools/gen-prayer-times.py --start 2027-11-01 --days 365 --check
  tools/gen-prayer-times.py --seed-from old-index.html     (one-time import)

Standard library only. Python 3.8 or newer.
"""
import argparse, csv, datetime as dt, json, math, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRAYERS = ["fajr", "dhuhr", "asr", "isha"]   # prayers with a scheduled iqamah
# Column order of the page's data array (see index.html):
# 0 fajr adhan, 1 fajr iqamah, 2 sunrise, 3 dhuhr adhan, 4 dhuhr iqamah,
# 5 asr adhan, 6 asr iqamah, 7 maghrib adhan, 8 maghrib iqamah, 9 isha adhan, 10 isha iqamah


# ---------- astronomy (NOAA solar position, good to well under a minute) ----------
def _sun(d, lon):
    jd = d.toordinal() + 1721424.5 + 0.5 - lon / 360.0
    T = (jd - 2451545.0) / 36525.0
    L0 = (280.46646 + T * (36000.76983 + T * 0.0003032)) % 360
    M = 357.52911 + T * (35999.05029 - 0.0001537 * T)
    e = 0.016708634 - T * (0.000042037 + 0.0000001267 * T)
    Mr = math.radians(M)
    C = (math.sin(Mr) * (1.914602 - T * (0.004817 + 0.000014 * T))
         + math.sin(2 * Mr) * (0.019993 - 0.000101 * T) + math.sin(3 * Mr) * 0.000289)
    om = 125.04 - 1934.136 * T
    lam = L0 + C - 0.00569 - 0.00478 * math.sin(math.radians(om))
    eps0 = 23 + (26 + (21.448 - T * (46.815 + T * (0.00059 - T * 0.001813))) / 60) / 60
    eps = eps0 + 0.00256 * math.cos(math.radians(om))
    dec = math.degrees(math.asin(math.sin(math.radians(eps)) * math.sin(math.radians(lam))))
    y = math.tan(math.radians(eps / 2)) ** 2
    L0r = math.radians(L0)
    eot = 4 * math.degrees(y * math.sin(2 * L0r) - 2 * e * math.sin(Mr)
                           + 4 * e * y * math.sin(Mr) * math.cos(2 * L0r)
                           - 0.5 * y * y * math.sin(4 * L0r) - 1.25 * e * e * math.sin(2 * Mr))
    return dec, eot


def _nth_sunday(y, m, n):
    x = dt.date(y, m, 1)
    x += dt.timedelta((6 - x.weekday()) % 7)
    return x + dt.timedelta(7 * (n - 1))


def utc_offset(d):
    """US Pacific: daylight time from the 2nd Sunday of March to the 1st Sunday of November."""
    return -7 if _nth_sunday(d.year, 3, 2) <= d < _nth_sunday(d.year, 11, 1) else -8


def _hour_angle(dec, lat, alt):
    la, de, a = map(math.radians, (lat, dec, alt))
    c = (math.sin(a) - math.sin(la) * math.sin(de)) / (math.cos(la) * math.cos(de))
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def adhan_minutes(d, cfg):
    """Whole minutes after local midnight, rounded so a prayer is never announced early."""
    lat, lon = cfg["latitude"], cfg["longitude"]
    dec, eot = _sun(d, lon)
    noon = 12 + utc_offset(d) - lon / 15 - eot / 60            # clock hours
    at = lambda h: noon + h / 15
    sun_ha = _hour_angle(dec, lat, -0.833)                      # sunrise / sunset
    asr_alt = math.degrees(math.atan(1 / (cfg["asr_shadow_factor"] + math.tan(math.radians(abs(lat - dec))))))
    up = lambda hrs: math.ceil(hrs * 60 - 1e-9)
    return {
        "fajr": up(at(-_hour_angle(dec, lat, -cfg["fajr_angle"]))),
        "sunrise": math.floor(at(-sun_ha) * 60 + 1e-9),         # sunrise rounds down
        "dhuhr": up(noon) + cfg["dhuhr_margin_minutes"],
        "asr": up(at(_hour_angle(dec, lat, asr_alt))),
        "maghrib": up(at(sun_ha)) + cfg["maghrib_margin_minutes"],
        "isha": up(at(_hour_angle(dec, lat, -cfg["isha_angle"]))),
    }


# ---------- iqamah schedule ----------
def hm(text):
    h, m = text.strip().split(":")
    return int(h) * 60 + int(m)


def fmt(m):
    return "%02d:%02d" % (m // 60, m % 60)


def load_schedule(path):
    """Rows of from_date,prayer,iqamah. The latest row on or before a day applies to that day."""
    sched = {p: [] for p in PRAYERS}
    with open(path, newline="") as f:
        rows = [r for r in csv.reader(f) if r and not r[0].lstrip().startswith("#")]
    if [c.strip() for c in rows[0]] != ["from_date", "prayer", "iqamah"]:
        sys.exit("%s: first line must be: from_date,prayer,iqamah" % path)
    for n, r in enumerate(rows[1:], 2):
        try:
            d = dt.date.fromisoformat(r[0].strip()); p = r[1].strip().lower(); t = hm(r[2])
        except Exception:
            sys.exit("%s: bad row %r (want 2026-11-01,fajr,05:30)" % (path, r))
        if p not in sched:
            sys.exit("%s: unknown prayer %r (use fajr, dhuhr, asr, isha)" % (path, p))
        sched[p].append((d, t))
    for p in sched:
        sched[p].sort()
    return sched


def iqamah_for(sched, p, d):
    t = None
    for start, tm in sched[p]:
        if start <= d:
            t = tm
    if t is None:
        sys.exit("No iqamah time for %s on %s: add a row on or before that date." % (p, d))
    return t


# ---------- build ----------
def build(start, days, cfg, sched):
    rows = []
    for i in range(days):
        d = start + dt.timedelta(i)
        a = adhan_minutes(d, cfg)
        rows.append([a["fajr"], iqamah_for(sched, "fajr", d), a["sunrise"],
                     a["dhuhr"], iqamah_for(sched, "dhuhr", d),
                     a["asr"], iqamah_for(sched, "asr", d),
                     a["maghrib"], a["maghrib"] + cfg["maghrib_iqamah_after_adhan_minutes"],
                     a["isha"], iqamah_for(sched, "isha", d)])
    return rows


def sanity(rows, start):
    for i, r in enumerate(rows):
        d = start + dt.timedelta(i)
        order = [r[0], r[1], r[2], r[3], r[5], r[7], r[9]]
        if order != sorted(order):
            sys.exit("%s: times out of order %s" % (d, [fmt(x) for x in order]))
        if r[1] < r[0] or r[4] < r[3] or r[6] < r[5] or r[10] < r[9]:
            sys.exit("%s: an iqamah is before its adhan (%s)" % (d, [fmt(x) for x in r]))
        if r[1] >= r[2]:
            sys.exit("%s: Fajr iqamah %s is not before sunrise %s" % (d, fmt(r[1]), fmt(r[2])))


def encode(rows):
    cols = [[r[c] for r in rows] for c in range(11)]
    enc = [[c[0]] + [c[i] - c[i - 1] for i in range(1, len(c))] for c in cols]
    return "var D = " + json.dumps(enc, separators=(",", ":")) + ";"


def write_page(path, rows, start, cfg, spreadsheet_note):
    src = open(path, encoding="utf-8").read()
    n = len(rows)
    jum = hm(cfg["jumuah"])
    src, k1 = re.subn(r"var D = \[\[.*?\]\];", lambda m: encode(rows), src, count=1, flags=re.S)
    src, k2 = re.subn(r'var START = "[0-9-]+", NDAYS = \d+, MGOFF = \d+;',
                      'var START = "%s", NDAYS = %d, MGOFF = %d;' % (start, n, cfg["maghrib_iqamah_after_adhan_minutes"]), src, count=1)
    src, k3 = re.subn(r'var JUM = \d+, JUMWHERE = "[^"]*";',
                      'var JUM = %d, JUMWHERE = "%s";' % (jum, cfg["jumuah_place"]), src, count=1)
    src, k4 = re.subn(r"<!-- Generated (?:from|by) .*? -->",
                      "<!-- Generated by tools/gen-prayer-times.py (replaces gen-salah-display.py) from config/settings.json and config/iqamah-schedule.csv. Do not hand edit. -->",
                      src, count=1)
    # Pis installed earlier only accept a page that contains "gen-salah-display.py" in this header.
    if (k1, k2, k3, k4) != (1, 1, 1, 1):
        sys.exit("index.html does not have the expected data lines (%s); nothing written." % ((k1, k2, k3, k4),))
    open(path, "w", encoding="utf-8").write(src)


def write_csv(path, rows, start):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    head = ["date", "day", "fajr_adhan", "fajr_iqamah", "sunrise", "dhuhr_adhan", "dhuhr_iqamah",
            "asr_adhan", "asr_iqamah", "maghrib_adhan", "maghrib_iqamah", "isha_adhan", "isha_iqamah"]
    with open(path, "w", newline="") as f:
        w = csv.writer(f); w.writerow(head)
        for i, r in enumerate(rows):
            d = start + dt.timedelta(i)
            w.writerow([d.isoformat(), d.strftime("%a")] + [fmt(x) for x in r])


# ---------- one-time import of the board's existing schedule ----------
def seed(old_html, out_csv):
    src = open(old_html, encoding="utf-8").read()
    D = json.loads(re.search(r"var D = (\[\[.*?\]\]);", src, re.S).group(1))
    start = dt.date.fromisoformat(re.search(r'START = "([0-9-]+)"', src).group(1))
    cols = []
    for c in D:
        o = [c[0]]
        for x in c[1:]:
            o.append(o[-1] + x)
        cols.append(o)
    idx = {"fajr": 1, "dhuhr": 4, "asr": 6, "isha": 10}
    with open(out_csv, "w", newline="") as f:
        f.write("# Iqamah times set by the masjid. A row applies from its date until the next row for the same prayer.\n")
        f.write("# Times are 24-hour clock time (so they already account for daylight saving). Add a row to change a time.\n")
        w = csv.writer(f); w.writerow(["from_date", "prayer", "iqamah"])
        rows = []
        for p, c in idx.items():
            prev = None
            for i, v in enumerate(cols[c]):
                if v != prev:
                    rows.append(((start + dt.timedelta(i)).isoformat(), p, fmt(v))); prev = v
        for r in sorted(rows):
            w.writerow(r)
    print("wrote %s (%d rows)" % (out_csv, len(rows)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", help="first day, YYYY-MM-DD")
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--check", action="store_true", help="calculate and check only; write nothing")
    ap.add_argument("--seed-from", metavar="OLD_INDEX_HTML", help="write config/iqamah-schedule.csv from an old page")
    a = ap.parse_args()
    sched_path = os.path.join(ROOT, "config", "iqamah-schedule.csv")
    if a.seed_from:
        return seed(a.seed_from, sched_path)
    if not a.start:
        ap.error("--start is required")
    start = dt.date.fromisoformat(a.start)
    cfg = json.load(open(os.path.join(ROOT, "config", "settings.json")))
    sched = load_schedule(sched_path)
    rows = build(start, a.days, cfg, sched)
    sanity(rows, start)
    end = start + dt.timedelta(a.days - 1)
    print("OK: %s to %s, %d days, %s %g/%g deg, Asr factor %g" % (
        start, end, a.days, cfg["method"], cfg["fajr_angle"], cfg["isha_angle"], cfg["asr_shadow_factor"]))
    if a.check:
        return
    write_page(os.path.join(ROOT, "index.html"), rows, a.start, cfg, None)
    write_csv(os.path.join(ROOT, "times", "prayer-times.csv"), rows, start)
    print("wrote index.html and times/prayer-times.csv")


if __name__ == "__main__":
    main()
