#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RASSEGNA STAMPA FP - raccolta notizie da feed RSS/Atom.

Solo libreria standard (nessuna dipendenza da installare).
Uso:  python fetch_news.py [--config config.json] [--data-dir data] [--scheduled]
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import gzip
import hashlib
import html
import json
import math
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
UA = "Mozilla/5.0 (compatible; RassegnaStampaFP/1.0)"
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")
BAD_IMG = ("pixel", "spacer", "1x1", "blank.", "tracking", "/ads/")
STOP = set(
    "che con per una uno gli del della dello dei delle dal dalla nel nella sul sulla non sono come "
    "più dopo anche tra fra suo sua suoi loro questo questa essere stato stata hanno ecco quando "
    "dove mentre ancora oggi ieri video foto live ultime notizie sulle nelle degli alla alle".split()
)


# --------------------------------------------------------------------------- rete
def http_get(url: str, timeout: int = 20, limit: int = 6_000_000, tries: int = 2) -> bytes:
    last: Exception | None = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": UA,
                    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, text/html;q=0.8, */*;q=0.5",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read(limit)
            if data[:2] == b"\x1f\x8b":
                data = gzip.decompress(data)
            return data
        except Exception as e:  # noqa: BLE001
            last = e
    raise last  # type: ignore[misc]


# --------------------------------------------------------------------------- parsing
def local(tag) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def text_of(el, names) -> str:
    for c in el:
        if local(c.tag) in names:
            t = "".join(c.itertext()).strip()
            if t:
                return t
    return ""


def clean_text(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def entry_link(el) -> str:
    fallback = ""
    for c in el:
        if local(c.tag) == "link":
            if c.get("href"):
                if c.get("rel") in (None, "alternate"):
                    return c.get("href").strip()
                fallback = fallback or c.get("href").strip()
            elif (c.text or "").strip():
                return c.text.strip()
    guid = text_of(el, {"guid", "id"})
    if guid.startswith("http"):
        return guid
    return fallback


def parse_date(s: str):
    if not s:
        return None
    s = s.strip()
    try:
        d = parsedate_to_datetime(s)
    except Exception:  # noqa: BLE001
        d = None
    if d is None:
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:  # noqa: BLE001
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)


def good_image(u: str, base: str) -> str:
    if not u:
        return ""
    u = html.unescape(u.strip())
    u = urllib.parse.urljoin(base, u)
    if not u.lower().startswith(("http://", "https://")):
        return ""
    if any(b in u.lower() for b in BAD_IMG):
        return ""
    return u


def entry_image(el, base: str) -> str:
    cands = []
    for c in el.iter():
        n = local(c.tag)
        u = c.get("url") or ""
        if not u:
            continue
        ext_ok = u.lower().split("?")[0].endswith(IMG_EXT)
        typ = c.get("type", "")
        if n == "thumbnail":
            cands.append((1, u))
        elif n == "content" and (c.get("medium") == "image" or typ.startswith("image") or ext_ok):
            cands.append((0, u))
        elif n == "enclosure" and (typ.startswith("image") or ext_ok):
            cands.append((2, u))
    for _, u in sorted(cands):
        g = good_image(u, base)
        if g:
            return g
    for c in el:
        if local(c.tag) in ("encoded", "description", "summary", "content"):
            m = re.search(r"""<img[^>]+?src=["']([^"']+)""", "".join(c.itertext()) or "", re.I)
            if m:
                g = good_image(m.group(1), base)
                if g:
                    return g
    return ""


def parse_feed(data: bytes) -> list[dict]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        txt = data.decode("utf-8", errors="replace")
        txt = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", txt)
        txt = re.sub(r"^<\?xml[^>]*\?>", "", txt.lstrip("﻿ \n\r\t"))
        root = ET.fromstring(txt)
    out = []
    for el in root.iter():
        if local(el.tag) not in ("item", "entry"):
            continue
        link = entry_link(el)
        out.append(
            {
                "title": clean_text(text_of(el, {"title"})),
                "link": link,
                "date": parse_date(text_of(el, {"pubdate", "published", "updated", "date"})),
                "summary": clean_text(text_of(el, {"description", "summary", "encoded"}))[:400],
                "image": entry_image(el, link),
            }
        )
    return out


def canon_link(url: str) -> str:
    p = urllib.parse.urlparse(url.strip())
    q = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
        if not (k.lower().startswith("utm_") or k.lower() in {"fbclid", "gclid", "ref", "cmp", "refresh_ce", "wt_mc"})
    ]
    return urllib.parse.urlunparse((p.scheme.lower(), p.netloc.lower(), p.path, "", urllib.parse.urlencode(q), ""))


def item_id(link: str) -> str:
    return hashlib.sha1(canon_link(link).encode()).hexdigest()[:12]


# --------------------------------------------------------------------------- classificazione e punteggi
def compile_kw(words):
    if not words:
        return None
    alt = "|".join(re.escape(w.lower()) for w in sorted(set(words), key=len, reverse=True))
    return re.compile(r"(?<!\w)(?:%s)(?!\w)" % alt)


def count_hits(rx, text: str) -> int:
    if rx is None:
        return 0
    return len({m.group(0) for m in rx.finditer(text.lower())})


def tokens(title: str) -> set[str]:
    return {t for t in re.findall(r"[a-zàèéìòù0-9']{4,}", title.lower()) if t not in STOP}


def cluster_items(items: list[dict]) -> None:
    """Raggruppa titoli simili (stessa notizia da più testate)."""
    n = len(items)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    toks = [tokens(it["title"]) for it in items]
    for i in range(n):
        if len(toks[i]) < 3:
            continue
        for j in range(i + 1, n):
            if len(toks[j]) < 3:
                continue
            shared = len(toks[i] & toks[j])
            if shared >= 3 and (shared / min(len(toks[i]), len(toks[j])) >= 0.5 or shared / len(toks[i] | toks[j]) >= 0.4):
                parent[find(j)] = find(i)
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    for members in groups.values():
        srcs = {items[i]["source"] for i in members}
        cid = min(items[i]["id"] for i in members)
        for i in members:
            items[i]["cluster"] = cid
            items[i]["n_src"] = len(srcs)


def score_item(it: dict, cfg: dict, now: datetime) -> None:
    w = cfg["weights"][it["area"]]
    pub = datetime.fromisoformat(it["published"].replace("Z", "+00:00"))
    hours = max(0.0, (now - pub).total_seconds() / 3600)
    prom, hits = it.pop("_prom", 0.5), it.pop("_impact_hits", 0)
    auth, job = it.pop("_auth", 0.5), it.pop("_job", 0.5)
    s = {
        "novita": 2 ** (-hours / 12),
        "impatto": 0.65 * prom + 0.35 * min(1.0, hits / 2),
        "rete": (min(it.get("n_src", 1), 5) - 1) / 4,
        "autorevolezza": auth,
    }
    if "lavoro" in w:
        s["lavoro"] = job
    tot = sum(w.values())
    it["score"] = round(100 * sum(w[k] * s[k] for k in w) / tot, 1)
    it["s"] = {k: round(v, 2) for k, v in s.items()}


# --------------------------------------------------------------------------- arricchimenti opzionali
def og_image(page_url: str) -> str:
    try:
        raw = http_get(page_url, timeout=8, limit=250_000, tries=1).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return ""
    for pat in (
        r"""<meta[^>]+(?:property|name)=["'](?:og:image|twitter:image)["'][^>]+content=["']([^"']+)""",
        r"""<meta[^>]+content=["']([^"']+)["'][^>]+(?:property|name)=["'](?:og:image|twitter:image)["']""",
    ):
        m = re.search(pat, raw, re.I)
        if m:
            g = good_image(m.group(1), page_url)
            if g:
                return g
    return ""


def translate_it(text: str) -> str:
    """Traduzione facoltativa tramite endpoint pubblico non ufficiale; in caso di errore si tiene l'originale."""
    try:
        url = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=it&dt=t&q=" + urllib.parse.quote(text)
        data = json.loads(http_get(url, timeout=8, limit=200_000, tries=1).decode("utf-8"))
        out = "".join(seg[0] for seg in data[0] if seg and seg[0])
        return out.strip() or text
    except Exception:  # noqa: BLE001
        return text


# --------------------------------------------------------------------------- archivio
def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def dump_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def rebuild_index(data_dir: Path, cfg: dict, now: datetime, status: list[dict], keep_updated: bool) -> None:
    tz = ZoneInfo(cfg["timezone"])
    limit = (now.astimezone(tz) - timedelta(days=cfg["retention_days"])).date().isoformat()
    dates: dict[str, int] = {}
    for f in sorted((data_dir / "days").glob("*.json")):
        d = f.stem
        if d < limit:
            f.unlink()
            continue
        dates[d] = len(load_json(f, {}).get("items", []))
    old = load_json(data_dir / "index.json", {})
    dump_json(
        data_dir / "index.json",
        {
            "updated": old.get("updated") if keep_updated else now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "retention_days": cfg["retention_days"],
            "top_n": cfg["top_n"],
            "areas": cfg["areas"],
            "categories": cfg["categories"],
            "dates": dates,
            "status": status if status else old.get("status", []),
        },
    )


# --------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--scheduled", action="store_true", help="esegue solo alle ore previste (gestisce ora legale/solare)")
    args = ap.parse_args()

    cfg = load_json(Path(args.config), None)
    if not cfg:
        print("config.json non leggibile", file=sys.stderr)
        return 2
    data_dir = Path(args.data_dir)
    tz = ZoneInfo(cfg["timezone"])
    now = datetime.now(timezone.utc)
    local_now = now.astimezone(tz)

    if args.scheduled:
        ok_hours = {h + k for h in cfg["schedule_hours"] for k in (0, 1)}
        last = load_json(data_dir / "index.json", {}).get("updated")
        last_dt = parse_date(last) if last else None
        if local_now.hour not in ok_hours or (last_dt and now - last_dt < timedelta(hours=3)):
            print(f"Salto: ora locale {local_now:%H:%M}, ultimo aggiornamento {last}")
            return 0

    cats = {c["id"]: c for c in cfg["categories"]}
    area_cats = {a: [c["id"] for c in cfg["categories"] if c["area"] == a] for a in cfg["areas"]}
    rx_cat = {cid: compile_kw(kws) for cid, kws in cfg["classifier"].items()}
    rx_impact = compile_kw(cfg.get("impact_keywords"))
    rx_job = compile_kw(cfg.get("job_keywords"))

    # 1) scarica tutti i feed in parallelo
    jobs = []
    for src in cfg["sources"]:
        if not src.get("enabled", True):
            continue
        for fd in src["feeds"]:
            if fd.get("url"):
                jobs.append((src, fd))

    def work(job):
        src, fd = job
        try:
            items = parse_feed(http_get(fd["url"]))
            return job, items, None
        except Exception as e:  # noqa: BLE001
            return job, [], f"{type(e).__name__}: {e}"[:160]

    status, fresh = [], {}
    with cf.ThreadPoolExecutor(max_workers=10) as ex:
        results = list(ex.map(work, jobs))

    max_age = timedelta(days=cfg["max_age_days"])
    for (src, fd), items, err in results:
        n_ok = 0
        for idx, e in enumerate(items):
            link = e["link"]
            if not e["title"] or not link.lower().startswith(("http://", "https://")):
                continue
            pub = e["date"] or now
            if pub > now + timedelta(hours=1):
                pub = now
            if now - pub > max_age:
                continue
            text = f'{e["title"]} {e["summary"]}'
            cat = fd.get("cat", "auto")
            if cat == "auto":
                allowed = area_cats.get(fd.get("area"), list(cats))
                scored = sorted(((count_hits(rx_cat.get(c), text), c) for c in allowed), reverse=True)
                cat = scored[0][1] if scored and scored[0][0] > 0 else fd.get("default_cat")
            if cat not in cats:
                continue
            area = cats[cat]["area"]
            iid = item_id(link)
            if iid in fresh:
                continue
            fresh[iid] = {
                "id": iid,
                "title": e["title"],
                "link": link,
                "image": e["image"],
                "source": src["name"],
                "cat": cat,
                "area": area,
                "published": pub.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "_prom": 1 - idx / max(len(items), 1),
                "_impact_hits": count_hits(rx_impact, text),
                "_auth": float(src.get("authority", 0.5)),
                "_job": min(1.0, float(src.get("pro_fit", 0.5)) * 0.7 + 0.3 * min(1.0, count_hits(rx_job, text) / 2))
                if rx_job
                else float(src.get("pro_fit", 0.5)),
                "_lang": src.get("lang", "it"),
            }
            n_ok += 1
        status.append({"source": src["name"], "cat": fd.get("cat"), "url": fd["url"], "ok": err is None, "n": n_ok, "error": err})

    ok_feeds = sum(1 for s in status if s["ok"])
    print(f"Feed ok: {ok_feeds}/{len(status)} - notizie nuove/aggiornate: {len(fresh)}")
    if ok_feeds == 0:
        print("Nessun feed raggiungibile: non modifico l'archivio.", file=sys.stderr)
        return 1

    # 2) clustering + punteggi
    items = list(fresh.values())
    cluster_items(items)
    for it in items:
        score_item(it, cfg, now)

    # 3) unione con l'archivio dei giorni coinvolti
    by_day: dict[str, dict[str, dict]] = {}
    for it in items:
        day = datetime.fromisoformat(it["published"].replace("Z", "+00:00")).astimezone(tz).date().isoformat()
        if day not in by_day:
            by_day[day] = {x["id"]: x for x in load_json(data_dir / "days" / f"{day}.json", {}).get("items", [])}
    new_ids = set()
    for it in items:
        day = datetime.fromisoformat(it["published"].replace("Z", "+00:00")).astimezone(tz).date().isoformat()
        old = by_day[day].get(it["id"])
        lang = it.pop("_lang")
        if old:
            if old.get("title_orig"):  # titolo già tradotto
                it["title_orig"], it["title"] = old["title_orig"], old["title"]
            if not it["image"] and old.get("image"):
                it["image"] = old["image"]
        else:
            new_ids.add(it["id"])
            it["_lang"] = lang
        by_day[day][it["id"]] = it

    # 4) immagini mancanti per le candidate migliori (og:image)
    cand = []
    for area in cfg["areas"]:
        pool = sorted((i for i in items if i["area"] == area and not i["image"]), key=lambda x: -x["score"])
        cand += pool[:12]
    if cand:
        with cf.ThreadPoolExecutor(max_workers=8) as ex:
            for it, img in zip(cand, ex.map(lambda c: og_image(c["link"]), cand)):
                if img:
                    it["image"] = img

    # 5) traduzione dei titoli inglesi (solo notizie nuove)
    if cfg.get("translate_to_italian"):
        tr = [i for i in items if i["id"] in new_ids and i.get("_lang") not in (None, "it")][:80]
        for it in tr:
            t = translate_it(it["title"])
            if t != it["title"]:
                it["title_orig"], it["title"] = it["title"], t
    for it in items:
        it.pop("_lang", None)

    # 6) limite per categoria/giorno e salvataggio
    cap = cfg["max_items_per_category_per_day"]
    for day, d in by_day.items():
        kept = []
        for cid in cats:
            grp = sorted((x for x in d.values() if x["cat"] == cid), key=lambda x: -x["score"])[:cap]
            kept += grp
        kept.sort(key=lambda x: x["published"], reverse=True)
        dump_json(data_dir / "days" / f"{day}.json", {"date": day, "items": kept})

    rebuild_index(data_dir, cfg, now, status, keep_updated=False)
    print(f"Giorni aggiornati: {', '.join(sorted(by_day))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
