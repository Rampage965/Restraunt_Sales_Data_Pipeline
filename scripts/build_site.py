"""Build the public restaurant website into site/public/.

Reads site/config.json (all owner-editable values) and menu.json (the same menu
the POS uses), renders the Jinja2 templates in site/templates/, and copies
site/assets/. Output is plain static HTML that can be hosted anywhere
(Netlify / GitHub Pages).

Usage:  python scripts/build_site.py           # launch build: fails if placeholders remain
        python scripts/build_site.py --draft   # preview build: allowed with placeholders,
                                               # marked noindex so Google ignores it
"""
import argparse
import json
import shutil
import sys
from pathlib import Path
from urllib.parse import quote_plus

from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
OUT = SITE / "public"

DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# (output file, template, page key used for meta description + active nav)
PAGES = [
    ("index.html", "index.html", "home"),
    ("menu.html", "menu.html", "menu"),
    ("about.html", "about.html", "about"),
    ("hours.html", "hours.html", "hours"),
    ("catering.html", "catering.html", "catering"),
    ("404.html", "404.html", None),
]


def fmt_time(hhmm):
    """'17:30' -> '5:30 PM', '12:00' -> '12 PM'."""
    h, m = map(int, hhmm.split(":"))
    suffix = "AM" if h < 12 or h == 24 else "PM"
    h12 = h % 12 or 12
    return f"{h12}:{m:02d} {suffix}" if m else f"{h12} {suffix}"


def to_min(hhmm):
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def merged_ranges(*schedules_for_day):
    """Union of several [[open, close], ...] lists for one day, e.g. dine-in + takeout,
    so Google sees the restaurant as open whenever either is available."""
    spans = sorted((to_min(s), to_min(e), s, e) for ranges in schedules_for_day for s, e in ranges)
    out = []
    for s_min, e_min, s, e in spans:
        if out and s_min <= to_min(out[-1][1]):
            if e_min > to_min(out[-1][1]):
                out[-1][1] = e
        else:
            out.append([s, e])
    return out


def takeout_note(cfg):
    """'Takeout from 11 AM, Tue–Fri' for days where takeout opens before dine-in."""
    early = []  # (day index, takeout start)
    for i, k in enumerate(DAY_KEYS):
        take, dine = cfg.get("takeout_hours", {}).get(k, []), cfg["hours"][k]
        if take and (not dine or to_min(take[0][0]) < to_min(dine[0][0])):
            early.append((i, take[0][0]))
    groups = []  # runs of consecutive days with the same start time
    for i, start in early:
        if groups and groups[-1][1] == i - 1 and groups[-1][2] == start:
            groups[-1][1] = i
        else:
            groups.append([i, i, start])
    short = [d[:3] for d in DAY_NAMES]
    return "; ".join(
        f"Takeout from {fmt_time(st)}, {short[a]}" + (f"–{short[b]}" if b > a else "")
        for a, b, st in groups)


IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")


def resolve_image(rel, fallback, missing):
    """Return the image path to use. `rel` is the filename from config.json; any
    extension works (hero.png is found for hero.jpg). If no file exists yet, use the
    placeholder and record `rel` as missing so it shows up as a launch blocker."""
    path = SITE / "assets" / rel
    if path.exists():
        return rel
    for ext in IMAGE_EXTS:
        alt = path.with_suffix(ext)
        if alt.exists():
            return str(Path(rel).with_suffix(ext))
    missing.append(f"missing image: site/assets/{rel}")
    return fallback


def load_menu():
    """Group menu.json items by category, keeping the file's category order."""
    items = json.loads((ROOT / "menu.json").read_text())
    groups = {}
    for item in items:
        groups.setdefault(item["category"], []).append(item)
    return [
        {
            "name": cat,
            "slug": slugify(cat),
            # Category names in menu.json start with "Veg" for vegetarian sections.
            "veg": cat.lower().startswith("veg"),
            "dishes": rows,
        }
        for cat, rows in groups.items()
    ]


def slugify(text):
    return "".join(c if c.isalnum() else "-" for c in text.lower()).strip("-").replace("--", "-")


def find_placeholders(value, path=""):
    """List config keys whose value still looks like a placeholder."""
    found = []
    if isinstance(value, dict):
        for k, v in value.items():
            if not k.startswith("_"):
                found += find_placeholders(v, f"{path}.{k}" if path else k)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            found += find_placeholders(v, f"{path}[{i}]")
    elif isinstance(value, str):
        low = value.lower()
        if any(s in low for s in ("placeholder", "example.com", "555-01", "55501")):
            found.append(path)
    return found


def launch_blockers(cfg):
    """Placeholder values plus any launch_checks item not yet set to true."""
    checks = cfg.get("launch_checks", {})
    return (find_placeholders({k: v for k, v in cfg.items() if k != "launch_checks"})
            + [f"launch_checks.{k}" for k, done in checks.items() if done is not True])


def json_ld(obj):
    # Escape "</" so text can never close the surrounding <script> tag.
    return json.dumps(obj, indent=2, ensure_ascii=False).replace("</", "<\\/")


def restaurant_schema(cfg, img, menu=None):
    """schema.org Restaurant markup (Google rich results)."""
    a = cfg["address"]
    base = cfg["site_url"].rstrip("/")
    data = {
        "@context": "https://schema.org",
        "@type": "Restaurant",
        "name": cfg["name"],
        "url": base + "/",
        "image": base + "/assets/" + img["hero"],
        "logo": base + "/assets/" + img["logo"],
        "telephone": cfg["phone_tel"],
        "priceRange": cfg["price_range"],
        "servesCuisine": cfg["cuisines"],
        "acceptsReservations": False,
        "menu": base + "/menu.html",
        "address": {
            "@type": "PostalAddress",
            "streetAddress": a["street"],
            "addressLocality": a["city"],
            "addressRegion": a["region"],
            "postalCode": a["postal_code"],
            "addressCountry": a["country"],
        },
        "openingHoursSpecification": [
            {"@type": "OpeningHoursSpecification", "dayOfWeek": DAY_NAMES[i],
             "opens": start, "closes": end}
            for i, key in enumerate(DAY_KEYS)
            for start, end in merged_ranges(cfg["hours"][key], cfg.get("takeout_hours", {}).get(key, []))
        ],
        "potentialAction": {
            "@type": "OrderAction",
            "target": cfg["ordering_url"],
        },
    }
    sameas = [u for u in cfg["social"].values() if u]
    if sameas:
        data["sameAs"] = sameas
    if menu:
        data["hasMenu"] = {
            "@type": "Menu",
            "name": "Menu",
            "hasMenuSection": [
                {
                    "@type": "MenuSection",
                    "name": cat["name"],
                    "hasMenuItem": [
                        {
                            "@type": "MenuItem",
                            "name": it["name"],
                            "description": it.get("description", ""),
                            "offers": {"@type": "Offer", "price": f"{it['price']:.2f}",
                                       "priceCurrency": "USD"},
                        }
                        for it in cat["dishes"]
                    ],
                }
                for cat in menu
            ],
        }
    return json_ld(data)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build the public website into site/public/.")
    parser.add_argument("--draft", action="store_true",
                        help="build even with placeholders; pages are marked noindex")
    draft = parser.parse_args(argv).draft  # argv=None reads the command line

    cfg = json.loads((SITE / "config.json").read_text())
    menu = load_menu()
    by_name = {it["name"]: it for cat in menu for it in cat["dishes"]}

    # Images: use the real file when it has been dropped into site/assets/img/,
    # otherwise the matching placeholder (and list it as a launch blocker).
    missing = []
    img = {
        "logo": resolve_image(cfg["logo"], "img/logo-placeholder.svg", missing),
        "hero": resolve_image(cfg["photos"]["hero"], "img/placeholder-hero.svg", missing),
        "about": resolve_image(cfg["photos"]["about"], "img/placeholder-about.svg", missing),
        "catering": resolve_image(cfg["photos"]["catering"], "img/placeholder-catering.svg", missing),
        "specials": resolve_image(cfg["specials"]["photo"], "img/placeholder-dish.svg", missing),
    }

    # Featured dishes must exist in menu.json so price/description stay in sync.
    featured = []
    for f in cfg["featured_dishes"]:
        item = by_name.get(f["name"])
        if not item:
            sys.exit(f"ERROR: featured dish '{f['name']}' not found in menu.json")
        featured.append({**item, "photo": resolve_image(f["photo"], "img/placeholder-dish.svg", missing)})

    blockers = launch_blockers(cfg) + missing
    if blockers and not draft:
        print(f"Not built: {len(blockers)} launch blocker(s) in site/config.json:")
        for key in blockers:
            print(f"  - {key}")
        sys.exit("Fix these, or run with --draft for a preview build.")

    a = cfg["address"]
    full_address = f"{a['street']}, {a['city']}, {a['region']} {a['postal_code']}"
    hours_rows = [
        {"key": k, "day": DAY_NAMES[i],
         "ranges": [f"{fmt_time(s)} – {fmt_time(e)}" for s, e in cfg["hours"][k]] or ["Closed"]}
        for i, k in enumerate(DAY_KEYS)
    ]

    env = Environment(loader=FileSystemLoader(SITE / "templates"),
                      autoescape=True, undefined=StrictUndefined,
                      trim_blocks=True, lstrip_blocks=True)
    common = {
        "cfg": cfg,
        "base_url": cfg["site_url"].rstrip("/"),
        "full_address": full_address,
        "directions_url": "https://www.google.com/maps/dir/?api=1&destination="
                          + quote_plus(f"{cfg['name']}, {full_address}"),
        # Address only (no business name) so the map always drops a pin.
        "map_embed_url": "https://www.google.com/maps?output=embed&z=16&q=" + quote_plus(full_address),
        "hours_rows": hours_rows,
        # Hours + timezone are embedded for the "Open now" badge in site.js.
        "hours_json": json_ld({"tz": cfg["timezone"], "hours": cfg["hours"],
                               "takeout": cfg.get("takeout_hours", {})}),
        "takeout_note": takeout_note(cfg),
        "img": img,
        "menu": menu,
        "featured": featured,
        "item_count": len(by_name),
        "draft": draft,
    }

    if OUT.exists():
        shutil.rmtree(OUT)
    # IMAGES.md (photo shot list) is for the owner, not the public site.
    shutil.copytree(SITE / "assets", OUT / "assets", ignore=shutil.ignore_patterns("*.md"))

    for out_name, tpl, key in PAGES:
        html = env.get_template(tpl).render(
            **common,
            page=key,
            description=cfg["meta_descriptions"].get(key, cfg["meta_descriptions"]["home"]),
            schema=restaurant_schema(cfg, img, menu if key == "menu" else None),
        )
        (OUT / out_name).write_text(html)

    # robots.txt + sitemap.xml for search engines.
    base = common["base_url"]
    urls = "".join(f"  <url><loc>{base}/{'' if p == 'index.html' else p}</loc></url>\n"
                   for p, _, k in PAGES if k)
    (OUT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + "</urlset>\n")
    # A draft must not be indexed: block crawlers until the launch build.
    robots = "Disallow: /" if draft else "Allow: /"
    (OUT / "robots.txt").write_text(f"User-agent: *\n{robots}\nSitemap: {base}/sitemap.xml\n")

    kind = "DRAFT (noindex)" if draft else "launch"
    shown = OUT.relative_to(ROOT) if OUT.is_relative_to(ROOT) else OUT  # tests build elsewhere
    print(f"Built {kind}: {len(PAGES)} pages, {len(by_name)} menu items -> {shown}/")
    if blockers:
        print(f"\nLaunch blockers still open ({len(blockers)}):")
        for key in blockers:
            print(f"  - {key}")


if __name__ == "__main__":
    main()
