"""Build static HTML pages from generated JSON data."""

import json
import posixpath
import shutil
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

DATA_DIR = Path("data")
USERS_DATA_DIR = DATA_DIR / "users"
DIST_DIR = Path("dist")
TEMPLATE_DIR = Path("templates")
STATIC_DIR = Path("static")


def load_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    with open(path) as f:
        return json.load(f)


def comma(value: int) -> str:
    return f"{value:,}"


def load_profile(data_dir: Path) -> dict | None:
    arcaea = load_json(data_dir / "arcaea.json")
    pjsk = load_json(data_dir / "pjsk.json")
    cytus2 = load_json(data_dir / "cytus2.json")
    phigros = load_json(data_dir / "phigros.json")
    recent = load_json(data_dir / "recent.json")

    if arcaea and not arcaea.get("b50"):
        arcaea = None
    if pjsk and not pjsk.get("b30"):
        pjsk = None
    if cytus2 and not cytus2.get("b30"):
        cytus2 = None
    if phigros and not (phigros.get("b27") or phigros.get("phi")):
        phigros = None
    if recent and not recent.get("recent"):
        recent = None

    entries = (arcaea, pjsk, cytus2, phigros, recent)
    user = next(
        (entry["user"] for entry in entries if entry and entry.get("user")),
        "unknown",
    )
    return {
        "user": user,
        "arcaea": arcaea,
        "pjsk": pjsk,
        "cytus2": cytus2,
        "phigros": phigros,
        "recent": recent,
    }


def discover_profiles() -> list[dict]:
    profiles = []
    primary = load_profile(DATA_DIR)
    if primary is not None:
        profiles.append({"path": "", "user": primary["user"], "data": primary})

    if USERS_DATA_DIR.is_dir():
        for profile_dir in sorted(
            path for path in USERS_DATA_DIR.iterdir() if path.is_dir()
        ):
            profile = load_profile(profile_dir)
            if profile is None:
                continue
            profiles.append(
                {
                    "path": f"users/{profile_dir.name}/",
                    "user": profile["user"],
                    "data": profile,
                }
            )
    return profiles


def build_profile_nav(profiles: list[dict], current: dict) -> list[dict]:
    start = current["path"].rstrip("/") or "."
    return [
        {
            "name": profile["user"],
            "href": posixpath.relpath(f"{profile['path']}index.html", start),
            "current": profile is current,
        }
        for profile in profiles
    ]


def build_profile(env: Environment, profile: dict, profiles: list[dict]) -> None:
    data = profile["data"]
    arcaea = data["arcaea"]
    pjsk = data["pjsk"]
    cytus2 = data["cytus2"]
    phigros = data["phigros"]
    recent = data["recent"]

    ctx = {
        "arcaea": arcaea,
        "pjsk": pjsk,
        "cytus2": cytus2,
        "phigros": phigros,
        "recent": recent,
        "base": "../" * len(Path(profile["path"]).parts),
        "profiles": build_profile_nav(profiles, profile),
    }

    out_dir = DIST_DIR / profile["path"]
    out_dir.mkdir(parents=True, exist_ok=True)

    index_template = "recent.html" if recent else "index.html"
    index_data = recent if recent else None
    if index_data is None:
        html = env.get_template(index_template).render(**ctx)
    else:
        html = env.get_template(index_template).render(data=index_data, **ctx)
    (out_dir / "index.html").write_text(html)

    if arcaea:
        html = env.get_template("arcaea_v7.html").render(data=arcaea, **ctx)
        (out_dir / "arcaea_v7.html").write_text(html)

    if pjsk:
        html = env.get_template("pjsk_b30.html").render(data=pjsk, **ctx)
        (out_dir / "pjsk_b30.html").write_text(html)

    if cytus2:
        html = env.get_template("cytus2_b30.html").render(data=cytus2, **ctx)
        (out_dir / "cytus2_b30.html").write_text(html)

    if phigros:
        html = env.get_template("phigros_b30.html").render(data=phigros, **ctx)
        (out_dir / "phigros_b30.html").write_text(html)

    if recent:
        html = env.get_template("recent.html").render(data=recent, **ctx)
        (out_dir / "recent.html").write_text(html)


def main():
    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    DIST_DIR.mkdir()

    env = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=True)
    env.filters["comma"] = comma

    profiles = discover_profiles()
    for profile in profiles:
        build_profile(env, profile, profiles)

    dist_static = DIST_DIR / "static"
    if STATIC_DIR.exists():
        shutil.copytree(STATIC_DIR, dist_static)

    jackets_src = DATA_DIR / "jackets"
    jackets_dst = DIST_DIR / "jackets"
    if jackets_src.exists():
        shutil.copytree(jackets_src, jackets_dst)

    pages = list(DIST_DIR.rglob("*.html"))
    print(f"Built {len(pages)} pages in {DIST_DIR}/")


if __name__ == "__main__":
    main()
