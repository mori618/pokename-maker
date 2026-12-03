#!/usr/bin/env python3
"""yurand.com のビルドスクリプト

  python3 scripts/build.py            # サイト + ゲームをすべてビルド
  python3 scripts/build.py --no-games # ゲームを取得せず、ページだけビルド（確認用）

出力先は dist/。Cloudflare Pages の設定は
  ビルドコマンド: python3 scripts/build.py
  出力ディレクトリ: dist
"""
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
PAGES = SITE / "pages"
DIST = ROOT / "dist"
WORK = ROOT / ".build"
BASE_URL = "https://yurand.com"

# ゲームの取得元。type=vite は npm ci && npm run build して dist/ を使う。
# type=static はリポジトリの中身をそのまま使う（exclude は公開しないもの）。
GAMES = [
    # puzzle-rogue は効果音のパスが "/sounds/..." の絶対パスなので、サブフォルダで動くよう置き換える
    # （ゲーム側の src/constants/sounds.js を相対パスに直したら patch は不要）
    {"id": "puzzle-rogue", "repo": "https://github.com/mori618/puzzle-rogue.git", "type": "vite",
     "patch": {"glob": "assets/*.js", "replace": [['"/sounds/', '"./sounds/'], ["'/sounds/", "'./sounds/"], ["`/sounds/", "`./sounds/"]]}},
    {"id": "ggdemon", "repo": "https://github.com/mori618/ggdemon.git", "type": "vite"},
    {"id": "fishing", "repo": "https://github.com/mori618/fishing.git", "type": "static"},
    {"id": "swing-jump", "repo": "https://github.com/mori618/swing-jump.git", "type": "static"},
]
STATIC_EXCLUDE = {
    ".git", ".github", "node_modules", "tests", "tools", "game_data_csv",
    "package.json", "package-lock.json",
}
STATIC_EXCLUDE_SUFFIX = (".md", ".ps1", ".txt", ".csv")

META_RE = re.compile(r"^\s*<!--meta\s+(\{.*?\})\s*-->\s*", re.S)


def node_env():
    """ゲームのフォルダでも、サイトのトップと同じ Node を使わせる。

    Cloudflare Pages のビルド環境は asdf でフォルダごとに Node を切り替えるため、
    取ってきたゲームのフォルダではバージョンが決まらず npm が動かない。
    トップで実行した node のバージョンを ASDF_NODEJS_VERSION で渡す。
    """
    env = dict(os.environ)
    try:
        ver = subprocess.run(
            ["node", "--version"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip().lstrip("v")
        if ver:
            env["ASDF_NODEJS_VERSION"] = ver
            print(f"node {ver}", flush=True)
    except (OSError, subprocess.CalledProcessError):
        pass
    return env


ENV = None


def run(cmd, cwd=None):
    global ENV
    if ENV is None:
        ENV = node_env()
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True, env=ENV)


IMG_EXTS = (".webp", ".png", ".jpg", ".jpeg", ".svg")
SLOT_RE = re.compile(r'<([a-zA-Z0-9]+)([^>]*?)\sdata-img="([^"]+)"([^>]*)>')
OPT_IMG_RE = re.compile(r'<img\s+data-optional\s+src="([^"]+)"([^>]*)>')


def find_asset(path):
    """/assets/img/x.webp を探す。拡張子が違っても（.png など）見つける。"""
    base = DIST / path.lstrip("/")
    stem = base.with_suffix("")
    for cand in [base] + [stem.with_suffix(e) for e in IMG_EXTS]:
        if cand.exists():
            return "/" + str(cand.relative_to(DIST)).replace("\\", "/")
    return None


def apply_slots(html):
    """画像スロット：ファイルがあれば表示、なければ色のまま（img は消す）。"""
    def slot(m):
        tag, before, path, after = m.groups()
        found = find_asset(path)
        attrs = before + after
        if not found:
            return f"<{tag}{attrs}>"
        if 'class="' in attrs:
            attrs = attrs.replace('class="', 'class="has-img ', 1)
        else:
            attrs += ' class="has-img"'
        bg = f"background-image:url('{found}')"
        if 'style="' in attrs:
            attrs = attrs.replace('style="', f'style="{bg};', 1)
            return f"<{tag}{attrs}>"
        return f'<{tag}{attrs} style="{bg}">'

    def opt_img(m):
        found = find_asset(m.group(1))
        return f'<img src="{found}"{m.group(2)}>' if found else ""

    html = SLOT_RE.sub(slot, html)
    html = OPT_IMG_RE.sub(opt_img, html)
    pattern = find_asset("/assets/img/bg/pattern.png")
    if pattern:
        html = html.replace(
            "</head>",
            f"<style>:root{{--bg-pattern:url('{pattern}');--bg-pattern-size:320px 320px}}</style>\n</head>",
            1,
        )
    return html


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def page_path(rel):
    if rel.name == "index.html":
        path = "/" + str(rel.parent).replace("\\", "/") + "/"
        return "/" if path == "/./" else path
    return "/" + str(rel).replace("\\", "/")


def post_thumb(post):
    return post.get("thumb") or f"/assets/img/blog/{post['slug']}.webp"


def post_card(post):
    return f"""        <a class="card c-blog" href="{post['path']}">
            <div class="card-art" data-img="{post_thumb(post)}"><span class="art-label">{esc(post.get('label', 'BLOG'))}</span></div>
            <div class="card-body">
                <div class="post-meta"><time datetime="{post['date']}">{post['date'].replace('-', '.')}</time><span class="cat">{esc(post.get('category', '開発日記'))}</span></div>
                <h3>{esc(post['title'])}</h3>
                <p>{esc(post.get('excerpt', post['description']))}</p>
            </div>
        </a>"""


def wrap_post(post, body, prev_post, next_post):
    nav = []
    nav.append(f'<a class="btn btn-sub" href="{prev_post["path"]}">前の記事</a>' if prev_post else "<span></span>")
    nav.append(f'<a class="btn btn-sub" href="{next_post["path"]}">次の記事</a>' if next_post else "<span></span>")
    return f"""<div class="narrow">
    <p class="breadcrumb"><a href="/">トップ</a> / <a href="/blog/">ブログ</a> / {esc(post['title'])}</p>
</div>
<header class="post-header narrow">
    <div class="post-meta"><time datetime="{post['date']}">{post['date'].replace('-', '.')}</time><span class="cat">{esc(post.get('category', '開発日記'))}</span></div>
    <h1>{esc(post['title'])}</h1>
    <div class="card-art c-blog" data-img="{post_thumb(post)}"><span class="art-label">{esc(post.get('label', 'BLOG'))}</span></div>
</header>
<article class="narrow prose c-blog">
{body}
    <nav class="post-nav" aria-label="記事の移動">{nav[0]}{nav[1]}</nav>
</article>
"""


def blog_index(posts):
    cards = "\n".join(post_card(p) for p in posts)
    return f"""<section class="page-hero wrap">
    <p class="eyebrow">BLOG</p>
    <h1>ブログ</h1>
    <p class="lead">ゲームを作りながら考えたこと、仕様の決め方、つまずいたところと直し方を書いています。遊ぶときの裏話としてどうぞ。</p>
</section>
<section class="section wrap">
    <div class="post-list">
{cards}
    </div>
</section>
"""


def latest_posts_section(posts):
    if not posts:
        return ""
    cards = "\n".join(post_card(p) for p in posts[:3])
    return f"""<section class="section wrap">
    <div class="section-head">
        <h2 class="sign"><span class="sign-icon" style="--c: var(--pink)" data-img="/assets/img/icons/blog.png"></span>新着ブログ</h2>
        <a class="link-more" href="/blog/">すべて見る</a>
    </div>
    <div class="post-list">
{cards}
    </div>
</section>"""


def render(layout, meta, body, path):
    page_title = meta["title"]
    full_title = page_title if meta.get("raw_title") else f"{page_title}｜yurand"
    og = find_asset(meta.get("og_image", "/assets/img/brand/og.png")) or find_asset("/assets/img/brand/og.png") or "/nickname/og-image.png"
    html = (
        layout.replace("{{title}}", esc(full_title))
        .replace("{{description}}", esc(meta["description"]))
        .replace("{{canonical}}", BASE_URL + path)
        .replace("{{og_type}}", meta.get("og_type", "article"))
        .replace("{{og_image}}", BASE_URL + og)
        .replace("{{nav_" + meta.get("nav", "") + "}}", ' aria-current="page"')
        .replace("{{content}}", body)
    )
    return re.sub(r"\{\{nav_[a-z]*\}\}", "", html)


def render_pages():
    layout = (SITE / "_layout.html").read_text(encoding="utf-8")
    pages = []
    for src in sorted(PAGES.rglob("*.html")):
        text = src.read_text(encoding="utf-8")
        m = META_RE.match(text)
        if not m:
            raise SystemExit(f"meta がありません: {src}")
        meta = json.loads(m.group(1))
        rel = src.relative_to(PAGES)
        pages.append({"meta": meta, "body": text[m.end():], "rel": rel, "path": page_path(rel)})

    # ブログ記事（pages/blog/<slug>/index.html, meta に "type": "post"）
    posts = []
    for pg in pages:
        if pg["meta"].get("type") == "post" and not pg["meta"].get("draft"):
            post = dict(pg["meta"])
            post["slug"] = pg["rel"].parent.name
            post["path"] = pg["path"]
            posts.append(post)
    posts.sort(key=lambda p: p["date"], reverse=True)

    if posts:
        layout = layout.replace("{{nav_blog_item}}", '<a href="/blog/"{{nav_blog}}>ブログ</a>')
        layout = layout.replace("{{footer_blog_item}}", '<a href="/blog/">ブログ</a>')
    else:
        layout = layout.replace("{{nav_blog_item}}", "").replace("{{footer_blog_item}}", "")

    urls = []

    def emit(path, meta, body):
        out = DIST / path.lstrip("/")
        if path.endswith("/"):
            out = out / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(apply_slots(render(layout, meta, body, path)), encoding="utf-8")
        if not meta.get("noindex"):
            urls.append((path, meta.get("priority", "0.6")))

    by_path = {p["path"]: p for p in posts}
    for pg in pages:
        meta, body, path = pg["meta"], pg["body"], pg["path"]
        if meta.get("type") == "post":
            if meta.get("draft"):
                continue
            i = posts.index(by_path[path])
            older = posts[i + 1] if i + 1 < len(posts) else None
            newer = posts[i - 1] if i > 0 else None
            body = wrap_post(by_path[path], body, older, newer)
            meta = dict(meta, nav="blog", og_image=post_thumb(by_path[path]))
        body = body.replace("{{latest_posts}}", latest_posts_section(posts))
        emit(path, meta, body)

    if posts:
        emit("/blog/", {
            "title": "ブログ",
            "description": "yurand のブログ。自作ゲームの開発日記、仕様の決め方、遊び方の補足を書いています。",
            "nav": "blog", "og_type": "website", "priority": "0.7",
        }, blog_index(posts))
    return urls


def copy_static():
    for item in SITE.iterdir():
        if item.name in ("pages", "_layout.html"):
            continue
        dest = DIST / item.name
        if item.is_dir():
            shutil.copytree(item, dest, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns(".gitkeep", ".DS_Store"))
        else:
            shutil.copy2(item, dest)


def copy_filtered(src: Path, dest: Path):
    def ignore(dirpath, names):
        at_root = Path(dirpath).resolve() == src.resolve()
        return [
            n for n in names
            if n in STATIC_EXCLUDE
            or n.endswith(STATIC_EXCLUDE_SUFFIX)
            or n.startswith(".")
            # リポジトリ直下の .js は開発用スクリプト（ゲーム本体は js/ と data/ にある）
            or (at_root and n.endswith(".js"))
        ]
    shutil.copytree(src, dest, ignore=ignore, dirs_exist_ok=True)


def build_games():
    WORK.mkdir(exist_ok=True)
    for g in GAMES:
        repo_dir = WORK / g["id"]
        if repo_dir.exists():
            shutil.rmtree(repo_dir)
        run(["git", "clone", "--depth", "1", g["repo"], str(repo_dir)])
        dest = DIST / "games" / g["id"] / "play"
        if g["type"] == "vite":
            run(["npm", "ci", "--no-audit", "--no-fund"], cwd=repo_dir)
            run(["npm", "run", "build"], cwd=repo_dir)
            shutil.copytree(repo_dir / "dist", dest, dirs_exist_ok=True)
        else:
            copy_filtered(repo_dir, dest)
        patch = g.get("patch")
        if patch:
            for f in dest.glob(patch["glob"]):
                s = f.read_text(encoding="utf-8")
                for a, b in patch["replace"]:
                    s = s.replace(a, b)
                f.write_text(s, encoding="utf-8")
        # ゲーム本体の画面は文章がほぼないので検索結果には出さず、紹介ページで評価してもらう
        index = dest / "index.html"
        html = index.read_text(encoding="utf-8")
        if 'name="robots"' not in html:
            html = re.sub(
                r"<head([^>]*)>",
                lambda m: f'<head{m.group(1)}>\n    <meta name="robots" content="noindex">',
                html,
                count=1,
            )
            index.write_text(html, encoding="utf-8")


def write_sitemap(urls):
    today = date.today().isoformat()
    entries = "\n".join(
        f"  <url><loc>{BASE_URL}{p}</loc><lastmod>{today}</lastmod><priority>{pr}</priority></url>"
        for p, pr in urls
    )
    (DIST / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{entries}\n</urlset>\n",
        encoding="utf-8",
    )


def main():
    with_games = "--no-games" not in sys.argv
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir()
    copy_static()
    urls = render_pages()
    urls.append(("/nickname/", "0.7"))
    if with_games:
        build_games()
    write_sitemap(urls)
    print(f"done: {len(urls)} pages in sitemap, games={'yes' if with_games else 'skipped'}")


if __name__ == "__main__":
    main()
