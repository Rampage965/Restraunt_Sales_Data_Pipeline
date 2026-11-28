"""Public website build (scripts/build_site.py).

Builds go to a temp folder (build_site.OUT is redirected), so the committed
site/public/ is never touched. The "launch-ready" test also uses a temp copy of
site/ with every placeholder filled in and dummy image files.
"""
import html
import json
import re
import shutil

import pytest

import build_site

ROOT = build_site.ROOT
PAGES = ["index.html", "menu.html", "about.html", "hours.html", "catering.html", "404.html"]


@pytest.fixture
def out(tmp_path, monkeypatch):
    target = tmp_path / "public"
    monkeypatch.setattr(build_site, "OUT", target)
    return target


@pytest.fixture
def launch_ready_site(tmp_path, monkeypatch):
    """A copy of site/ whose config has no placeholders and whose images all exist."""
    site = tmp_path / "site"
    shutil.copytree(build_site.SITE / "templates", site / "templates")
    shutil.copytree(build_site.SITE / "assets", site / "assets")
    cfg = json.loads((build_site.SITE / "config.json").read_text())
    cfg.update(site_url="https://www.rajni-test.com", email="hello@rajni-test.com",
               story=["Our real story."])
    cfg["catering"].update(intro="Real catering intro.", lead_time="48 hours notice.")
    cfg["launch_checks"] = {k: True for k in cfg["launch_checks"]}
    (site / "config.json").write_text(json.dumps(cfg))
    images = [cfg["logo"], *cfg["photos"].values(), cfg["specials"]["photo"],
              *(d["photo"] for d in cfg["featured_dishes"])]
    for rel in images:
        (site / "assets" / rel).write_bytes(b"fake image")  # build only checks the file exists
    monkeypatch.setattr(build_site, "SITE", site)
    monkeypatch.setattr(build_site, "OUT", site / "public")
    return site


# ------------------------------------------------------------------ launch vs draft

def test_launch_build_refuses_while_blockers_remain(out, capsys):
    with pytest.raises(SystemExit) as exc:
        build_site.main([])
    assert "--draft" in str(exc.value)  # tells the owner how to preview instead
    printed = capsys.readouterr().out
    assert "launch blocker" in printed
    # The real config still has these open, so they must be listed:
    for blocker in ("site_url", "launch_checks.hours_confirmed_by_owner",
                    "launch_checks.real_food_photos_no_ai_images_at_launch",
                    "missing image: site/assets/img/hero.jpg"):
        assert blocker in printed
    assert not out.exists()  # refused before writing anything


def test_draft_build_works_and_is_marked_preview(out, capsys):
    build_site.main(["--draft"])
    assert "DRAFT" in capsys.readouterr().out
    for page in PAGES:
        text = (out / page).read_text()
        assert 'class="draft-banner"' in text and "PREVIEW" in text, page
        assert '<meta name="robots" content="noindex">' in text, page
    assert "Disallow: /" in (out / "robots.txt").read_text()
    # Missing photos fall back to placeholders that actually exist.
    index = (out / "index.html").read_text()
    for src in re.findall(r'src="(assets/img/[^"]+)"', index):
        assert (out / src).exists(), src
    assert not (out / "assets/img/IMAGES.md").exists()  # owner notes aren't published


def test_launch_build_succeeds_when_everything_is_filled_in(launch_ready_site, capsys):
    build_site.main([])
    out = launch_ready_site / "public"
    assert "Built launch" in capsys.readouterr().out
    for page in PAGES:
        text = (out / page).read_text()
        assert "draft-banner" not in text, page
        noindex = '<meta name="robots" content="noindex">' in text
        assert noindex == (page == "404.html"), page  # only the 404 page stays out of Google
        # No placeholder images or "[Placeholder]" copy (the search box's HTML
        # placeholder= attribute is fine).
        assert "placeholder-" not in text and "[placeholder" not in text.lower(), page
    assert "Allow: /" in (out / "robots.txt").read_text()
    assert "https://www.rajni-test.com/menu.html" in (out / "sitemap.xml").read_text()


def test_launch_checks_block_on_their_own(launch_ready_site):
    cfg_path = launch_ready_site / "config.json"
    cfg = json.loads(cfg_path.read_text())
    cfg["launch_checks"]["menu_json_verified_against_live_toast_menu"] = False
    cfg_path.write_text(json.dumps(cfg))
    with pytest.raises(SystemExit):
        build_site.main([])


def test_missing_image_blocks_launch(launch_ready_site):
    (launch_ready_site / "assets/img/hero.jpg").unlink()
    with pytest.raises(SystemExit):
        build_site.main([])


def test_image_with_other_extension_is_picked_up(launch_ready_site):
    hero = launch_ready_site / "assets/img/hero.jpg"
    hero.rename(hero.with_suffix(".webp"))
    build_site.main([])
    assert 'src="assets/img/hero.webp"' in (launch_ready_site / "public/index.html").read_text()


# ------------------------------------------------------------------ menu page vs menu.json

def parse_menu_page(text):
    """[(category, [(name, price, description, unavailable), ...]), ...] in page order."""
    sections = []
    for sec in re.findall(r'<section class="menu-section" id="[^"]+">(.*?)</section>', text, re.S):
        category = html.unescape(re.search(r"<h2>(.*?)(?: <span|</h2>)", sec).group(1))
        dishes = []
        for li in re.findall(r'<li class="menu-item[^"]*"[^>]*>(.*?)</li>', sec, re.S):
            name = html.unescape(re.search(r"<h3>(.*?)</h3>", li).group(1))
            price = re.search(r'<span class="price">\$([\d.]+)</span>', li).group(1)
            desc = re.search(r"</div>\s*<p>(.*?)</p>", li, re.S)
            dishes.append((name, price, html.unescape(desc.group(1)) if desc else "",
                           "Currently unavailable" in li))
        sections.append((category, dishes))
    return sections


def test_menu_page_matches_menu_json(out):
    build_site.main(["--draft"])
    menu = json.loads((ROOT / "menu.json").read_text())

    expected = {}
    for item in menu:  # dict keeps menu.json's category order
        expected.setdefault(item["category"], []).append(
            (item["name"], f"{item['price']:.2f}", item.get("description", ""),
             not item.get("in_stock", True)))

    page = parse_menu_page((out / "menu.html").read_text())
    assert page == list(expected.items())  # same categories, dishes, order, prices, text, stock
    assert sum(len(d) for _, d in page) == len(menu)

    # The category jump bar links to every section.
    text = (out / "menu.html").read_text()
    chips = re.findall(r'<a href="#([^"]+)" data-target="\1">', text)
    sections = re.findall(r'<section class="menu-section" id="([^"]+)">', text)
    assert chips == sections and len(set(sections)) == len(expected)


def test_menu_schema_matches_menu_json(out):
    build_site.main(["--draft"])
    text = (out / "menu.html").read_text()
    data = json.loads(re.search(r'application/ld\+json">\s*(.*?)</script>', text, re.S).group(1))
    schema_items = [(s["name"], i["name"], i["offers"]["price"])
                    for s in data["hasMenu"]["hasMenuSection"] for i in s["hasMenuItem"]]
    menu = json.loads((ROOT / "menu.json").read_text())
    assert sorted(schema_items) == sorted((m["category"], m["name"], f"{m['price']:.2f}") for m in menu)


def test_featured_dish_must_exist_in_menu(launch_ready_site):
    cfg_path = launch_ready_site / "config.json"
    cfg = json.loads(cfg_path.read_text())
    cfg["featured_dishes"][0]["name"] = "Dish That Does Not Exist"
    cfg_path.write_text(json.dumps(cfg))
    with pytest.raises(SystemExit, match="not found in menu.json"):
        build_site.main(["--draft"])


# ------------------------------------------------------------------ hours helpers

def test_takeout_note_and_merged_schema_hours():
    cfg = json.loads((build_site.SITE / "config.json").read_text())
    assert build_site.takeout_note(cfg) == "Takeout from 11 AM, Tue–Fri"
    assert build_site.merged_ranges([["11:30", "22:00"]], [["11:00", "22:00"]]) == [["11:00", "22:00"]]
    assert build_site.merged_ranges([["11:30", "14:30"], ["17:00", "22:00"]], []) == \
        [["11:30", "14:30"], ["17:00", "22:00"]]
    assert build_site.fmt_time("00:00") == "12 AM" and build_site.fmt_time("12:30") == "12:30 PM"
