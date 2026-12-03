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


def render_pages():
    layout = (SITE / "_layout.html").read_text(encoding="utf-8")
    urls = []
    for src in sorted(PAGES.rglob("*.html")):
        text = src.read_text(encoding="utf-8")
        m = META_RE.match(text)
        if not m:
            raise SystemExit(f"meta がありません: {src}")
        meta = json.loads(m.group(1))
        body = text[m.end():]
        rel = src.relative_to(PAGES)
        out = DIST / rel
        if rel.name == "index.html":
            path = "/" + str(rel.parent).replace("\\", "/") + "/"
            path = "/" if path == "/./" else path
        else:
            path = "/" + str(rel).replace("\\", "/")
        page_title = meta["title"]
        full_title = page_title if meta.get("raw_title") else f"{page_title}｜yurand"
        html = (
            layout.replace("{{title}}", full_title)
            .replace("{{description}}", meta["description"])
            .replace("{{canonical}}", BASE_URL + path)
            .replace("{{og_type}}", meta.get("og_type", "article"))
            .replace("{{nav_" + meta.get("nav", "") + "}}", ' aria-current="page"')
            .replace("{{content}}", body)
        )
        html = re.sub(r"\{\{nav_[a-z]*\}\}", "", html)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html, encoding="utf-8")
        if not meta.get("noindex"):
            urls.append((path, meta.get("priority", "0.6")))
    return urls


def copy_static():
    for item in SITE.iterdir():
        if item.name in ("pages", "_layout.html"):
            continue
        dest = DIST / item.name
        if item.is_dir():
            shutil.copytree(item, dest, dirs_exist_ok=True)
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
