"""Generate JSON data from Y-Offline database for static page building."""

import json
import ssl
import time
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image
from y_offline.arcaea.utils import create_manager as arcaea_create_manager
from y_offline.base.pool import replay_best
from y_offline.cytus2.utils import create_manager as cytus2_create_manager
from y_offline.phigros.utils import create_manager as phigros_create_manager
from y_offline.pjsk.utils import create_manager as pjsk_create_manager
from y_offline.utils import Config

DATA_DIR = Path("data")
JACKET_DIR = DATA_DIR / "jackets"
JACKET_SIZE = 160

_ssl_ctx = ssl.create_default_context()
_ssl_ctx.check_hostname = False
_ssl_ctx.verify_mode = ssl.CERT_NONE

ARCAEA_DIFF_NAMES = {0: "Past", 1: "Present", 2: "Future", 3: "Beyond", 4: "Eternal"}
PJSK_DIFF_NAMES = {
    0: "Easy",
    1: "Normal",
    2: "Hard",
    3: "Expert",
    4: "Master",
    5: "Append",
}

CYTUS2_DIFF_NAMES = {
    0: "Easy",
    1: "Hard",
    2: "Chaos",
    3: "Glitch",
    4: "Crash",
}

PHIGROS_DIFF_NAMES = {
    -2: "Legacy",
    -1: "SP",
    0: "EZ",
    1: "HD",
    2: "IN",
    3: "AT",
}

DEFAULT_PJSK_CDN = "https://storage.sekai.best/sekai-jp-assets"
DEFAULT_CYTUS2_CDN = "https://wiki.biligame.com/cytus2/Special:FilePath"
DEFAULT_PHIGROS_CDN = (
    "https://cdn.jsdelivr.net/gh/7aGiven/Phigros_Resource@illustrationLowRes"
)


def load_config() -> tuple[Config, dict]:
    with open("config.toml", "rb") as f:
        raw = tomllib.load(f)
    config = Config.model_validate(raw)
    pages = raw.get("pages", {})
    return config, pages


def page_db_users(pages: dict, display_user: str) -> list[str]:
    """Y-Offline DB usernames whose records are merged into the page."""
    configured = pages.get("db_users")
    if configured is None:
        return [display_user]
    if not isinstance(configured, list) or not all(
        isinstance(user, str) and user for user in configured
    ):
        msg = "[pages].db_users must be a list of non-empty usernames"
        raise ValueError(msg)
    return list(dict.fromkeys(configured))


def records_for_users(
    mgr, table: str, users: list[str], *, order, limit: int | None = None
) -> list:
    records = []
    for user in users:
        records.extend(
            mgr._select_play_record(table, user=user, order=order, limit=limit)
        )
    field = order[0].strip("[]")
    records.sort(
        key=lambda record: getattr(record, field),
        reverse=order[1].upper() == "DESC",
    )
    return records


def best_pool(records: list, capacity: int) -> list:
    per_chart = {}
    for record in records:
        key = (record.song_id, record.rating_class)
        current = per_chart.get(key)
        if current is None or record.metric() > current.metric():
            per_chart[key] = record
    pool = sorted(per_chart.values(), key=lambda record: record.metric(), reverse=True)
    return pool[:capacity]


def arcaea_potential_trend(steps: list) -> list[dict]:
    trend = []
    last = None
    for record, pool in steps:
        top10 = pool[:10]
        denominator = len(pool) + len(top10)
        total = sum(r.play_ptt for r in pool) + sum(r.play_ptt for r in top10)
        potential = total / denominator if denominator else 0.0
        if last is None or potential != last:
            trend.append({"at": record.time, "potential": round(potential, 4)})
            last = potential
    return trend


def download_jacket(
    url: str, local_path: Path, crop_square: bool = False, *, warn: bool = True
) -> bool:
    """Download jacket image if not already cached, resize to JACKET_SIZE.

    When crop_square is True, the image is center-cropped to a 1:1 square
    before resizing — used for sources where covers are not uniformly square
    (e.g. bilibili wiki Cytus II banners are sometimes 3:1).
    """
    if local_path.exists():
        return True
    local_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 "
                    "y-offline-pages/0.1"
                )
            },
        )
        with urllib.request.urlopen(req, timeout=10, context=_ssl_ctx) as resp:
            local_path.write_bytes(resp.read())
        img = Image.open(local_path)
        if crop_square:
            w, h = img.size
            side = min(w, h)
            left = (w - side) // 2
            top = (h - side) // 2
            img = img.crop((left, top, left + side, top + side))
        img.thumbnail((JACKET_SIZE, JACKET_SIZE))
        img.save(local_path)
    except (OSError, ValueError) as e:
        if warn:
            print(f"  Warning: failed to download {url}: {e}")
        if local_path.exists():
            local_path.unlink()
        return False
    return True


JACKET_OVERRIDES_PATH = Path("arcaea_jacket_overrides.json")
CYTUS2_JACKET_OVERRIDES_PATH = Path("cytus2_jacket_overrides.json")


def _load_arcaea_overrides() -> dict[str, str]:
    """Load song_id -> full jacket URL overrides."""
    if JACKET_OVERRIDES_PATH.exists():
        with open(JACKET_OVERRIDES_PATH) as f:
            return json.load(f)
    return {}


def _load_cytus2_overrides() -> dict[str, str]:
    """Load song_id -> full jacket URL overrides for Cytus II."""
    if CYTUS2_JACKET_OVERRIDES_PATH.exists():
        with open(CYTUS2_JACKET_OVERRIDES_PATH) as f:
            return json.load(f)
    return {}


def arcaea_jacket(
    song_id: str, name_en: str, name_jp: str | None, overrides: dict[str, str]
) -> str:
    """Download Arcaea jacket and return local relative path."""
    local = JACKET_DIR / "arcaea" / f"{song_id}.webp"
    if song_id in overrides:
        url = overrides[song_id]
    else:
        page_name = urllib.parse.quote(name_jp or name_en)
        file_name = urllib.parse.quote(name_en)
        url = f"https://cdn.wikiwiki.jp/to/w/arcaea/{page_name}/::ref/{file_name}.jpg.webp"
    download_jacket(url, local)
    return f"jackets/arcaea/{song_id}.webp"


def pjsk_jacket(song_id: str, asset_map: dict[str, str], cdn: str) -> str:
    """Download PJSK jacket and return local relative path."""
    name = asset_map.get(song_id, f"jacket_s_{int(song_id):03d}")
    url = f"{cdn}/music/jacket/{name}/{name}.webp"
    local = JACKET_DIR / "pjsk" / f"{song_id}.webp"
    download_jacket(url, local)
    return f"jackets/pjsk/{song_id}.webp"


def cytus2_jacket(song_id: str, name: str, overrides: dict[str, str], cdn: str) -> str:
    """Download Cytus II jacket from bilibili wiki and return local relative path.

    Looks up `{cdn}/{name with spaces->_}.png` via MediaWiki Special:FilePath,
    which 302-redirects to the actual image. Falls back to overrides keyed by
    song_id when the name doesn't resolve cleanly (e.g. disambiguated titles).
    """
    local = JACKET_DIR / "cytus2" / f"{song_id}.webp"
    if song_id in overrides:
        url = overrides[song_id]
    else:
        page_name = urllib.parse.quote(name.replace(" ", "_"))
        url = f"{cdn}/{page_name}.png"
    download_jacket(url, local, crop_square=True)
    return f"jackets/cytus2/{song_id}.webp"


def phigros_jacket(song_id: str, difficulty: str, cdn: str) -> str:
    """Download Phigros illustration and return local relative path.

    SP charts are stored as `<song_id>.0`, while the illustration is named after
    the base song id. A few songs only ship per-difficulty illustrations
    (`<base>_<difficulty>.png`), so fall back to those when the base image is
    missing.
    """
    local = JACKET_DIR / "phigros" / f"{song_id}.webp"
    base_id = song_id.removesuffix(".0")
    names = [base_id]
    if difficulty.upper() in {"EZ", "HD", "IN", "AT"}:
        names.append(f"{base_id}_{difficulty.upper()}")

    for index, name in enumerate(names):
        page_name = urllib.parse.quote(name)
        url = f"{cdn}/{page_name}.png"
        if download_jacket(url, local, crop_square=True, warn=index == len(names) - 1):
            break
    return f"jackets/phigros/{song_id}.webp"


def serialize_arcaea_record(
    r,
    name_jp_map: dict[str, str | None],
    name_en_map: dict[str, str],
    overrides: dict[str, str],
) -> dict:
    name_jp = name_jp_map.get(r.song_id)
    name_en = name_en_map.get(r.song_id, r.name)
    return {
        "song_id": r.song_id,
        "name": r.name,
        "rating_class": r.rating_class,
        "difficulty": ARCAEA_DIFF_NAMES.get(r.rating_class, "?"),
        "rating": r.rating,
        "score": r.score,
        "play_ptt": round(r.play_ptt, 4),
        "pure": r.pure,
        "max_pure": r.max_pure,
        "far": r.far,
        "lost": r.lost,
        "accuracy": round(r.accuracy(), 6),
        "time": r.time,
        "jacket_url": arcaea_jacket(r.song_id, name_en, name_jp, overrides),
    }


def serialize_pjsk_record(r, asset_map: dict[str, str], cdn: str) -> dict:
    return {
        "song_id": r.song_id,
        "name": r.name,
        "rating_class": r.rating_class,
        "difficulty": PJSK_DIFF_NAMES.get(r.rating_class, "?"),
        "rating": r.rating,
        "metric": round(r.metric(), 4),
        "perfect": r.perfect,
        "great": r.great,
        "good": r.good,
        "bad": r.bad,
        "miss": r.miss,
        "accuracy": round(r.accuracy(), 6),
        "time": r.time,
        "jacket_url": pjsk_jacket(r.song_id, asset_map, cdn),
    }


def serialize_cytus2_record(r, overrides: dict[str, str], cdn: str) -> dict:
    total = r.sp + r.p + r.g + r.b + r.m
    return {
        "song_id": r.song_id,
        "name": r.name,
        "rating_class": r.rating_class,
        "difficulty": CYTUS2_DIFF_NAMES.get(r.rating_class, "?"),
        "rating": r.rating,
        "metric": round(r.metric(), 4),
        "sp": r.sp,
        "p": r.p,
        "g": r.g,
        "b": r.b,
        "m": r.m,
        "note": r.note,
        "total": total,
        "accuracy": round(r.accuracy(), 6),
        "time": r.time,
        "jacket_url": cytus2_jacket(r.song_id, r.name, overrides, cdn),
    }


def serialize_phigros_record(r, cdn: str) -> dict:
    difficulty = r.difficulty or PHIGROS_DIFF_NAMES.get(r.rating_class, "?")
    return {
        "song_id": r.song_id,
        "name": r.name,
        "rating_class": r.rating_class,
        "difficulty": difficulty,
        "rating": r.rating,
        "metric": round(r.metric(), 4),
        "perfect": r.perfect,
        "good": r.good,
        "bad": r.bad,
        "miss": r.miss,
        "note": r.note,
        "accuracy": round(r.accuracy(), 6),
        "time": r.time,
        "jacket_url": phigros_jacket(r.song_id, difficulty, cdn),
    }


def serialize_arcaea_recent_record(
    r,
    name_jp_map: dict[str, str | None],
    name_en_map: dict[str, str],
    overrides: dict[str, str],
) -> dict:
    data = serialize_arcaea_record(r, name_jp_map, name_en_map, overrides)
    data["game"] = "arcaea"
    return data


def serialize_pjsk_recent_record(r, asset_map: dict[str, str], cdn: str) -> dict:
    data = serialize_pjsk_record(r, asset_map, cdn)
    data["game"] = "pjsk"
    return data


def serialize_cytus2_recent_record(r, overrides: dict[str, str], cdn: str) -> dict:
    data = serialize_cytus2_record(r, overrides, cdn)
    data["game"] = "cytus2"
    return data


def serialize_phigros_recent_record(r, cdn: str) -> dict:
    data = serialize_phigros_record(r, cdn)
    data["game"] = "phigros"
    return data


def build_pjsk_asset_map(musics_path: Path) -> dict[str, str]:
    """Build song_id -> assetbundleName mapping from musics.json."""
    with open(musics_path) as f:
        musics = json.load(f)
    return {str(m["id"]): m["assetbundleName"] for m in musics}


def generate_arcaea(config: Config, user: str, db_users: list[str]) -> None:
    mgr = arcaea_create_manager(config)
    # The pool is replayed from records rather than read from the cached `*_best`
    # table, so the page stays consistent with the trend even when the live pool
    # has not been reindexed to the v7.0 capacity (30 -> 50). The ptt, top10 and
    # trend below all share this one replay.
    records_asc = records_for_users(
        mgr, "arcaea_record", db_users, order=("[time]", "ASC")
    )
    steps = replay_best(records_asc, mgr.best_capacity)
    b50 = steps[-1][1] if steps else []
    top10 = b50[:10]

    # Build song_id -> name maps from chart repo
    name_jp_map: dict[str, str | None] = {}
    name_en_map: dict[str, str] = {}
    for chart in mgr.chart_repo.all_charts():
        if chart.song_id not in name_jp_map:
            name_jp_map[chart.song_id] = chart.name_jp
            name_en_map[chart.song_id] = chart.name_en

    overrides = _load_arcaea_overrides()

    b50_ptt = sum(r.play_ptt for r in b50) / max(len(b50), 1)
    top10_ptt = sum(r.play_ptt for r in top10) / max(len(top10), 1)
    # v7.0: the top 10 carry double weight, and the denominator is the number of
    # summed terms (60 once the pool is full), not the pool size.
    ptt = (sum(r.play_ptt for r in b50) + sum(r.play_ptt for r in top10)) / max(
        len(b50) + len(top10), 1
    )

    def ser(r):
        return serialize_arcaea_record(r, name_jp_map, name_en_map, overrides)

    trend = arcaea_potential_trend(steps)

    data = {
        "user": user,
        "generated_at": int(time.time()),
        "ptt": round(ptt, 4),
        "b50_ptt": round(b50_ptt, 4),
        "top10_ptt": round(top10_ptt, 4),
        "b50": [ser(r) for r in b50],
        "top10": [ser(r) for r in top10],
        "trend": trend,
        "trend_min": min((p["potential"] for p in trend), default=0.0),
        "trend_max": max((p["potential"] for p in trend), default=0.0),
    }

    out = DATA_DIR / "arcaea.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    print(f"Generated {out} ({len(b50)} b50, top10 double weight)")


def generate_pjsk(config: Config, user: str, db_users: list[str], cdn: str) -> None:
    mgr = pjsk_create_manager(config)
    asset_map = build_pjsk_asset_map(config.pjsk.musics_json_path)
    records = records_for_users(mgr, "pjsk_record", db_users, order=("[time]", "ASC"))
    b30 = best_pool(records, mgr.best_capacity)

    data = {
        "user": user,
        "generated_at": int(time.time()),
        "b30": [serialize_pjsk_record(r, asset_map, cdn) for r in b30],
    }

    out = DATA_DIR / "pjsk.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    print(f"Generated {out} ({len(b30)} b30)")


def generate_cytus2(config: Config, user: str, db_users: list[str], cdn: str) -> None:
    mgr = cytus2_create_manager(config)
    records = records_for_users(mgr, "cytus2_record", db_users, order=("[time]", "ASC"))
    b30 = best_pool(records, mgr.best_capacity)
    overrides = _load_cytus2_overrides()

    b30_metric = sum(r.metric() for r in b30) / max(len(b30), 1)

    data = {
        "user": user,
        "generated_at": int(time.time()),
        "b30_metric": round(b30_metric, 4),
        "b30": [serialize_cytus2_record(r, overrides, cdn) for r in b30],
    }

    out = DATA_DIR / "cytus2.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    print(f"Generated {out} ({len(b30)} b30)")


def generate_phigros(config: Config, user: str, db_users: list[str], cdn: str) -> None:
    mgr = phigros_create_manager(config)
    records = records_for_users(
        mgr, "phigros_record", db_users, order=("[time]", "ASC")
    )
    rks, b27, phi = mgr._rks_from_pool(best_pool(records, mgr.best_capacity))

    data = {
        "user": user,
        "generated_at": int(time.time()),
        "rks": round(rks, 4),
        "b27": [serialize_phigros_record(r, cdn) for r in b27],
        "phi": [serialize_phigros_record(r, cdn) for r in phi],
    }

    out = DATA_DIR / "phigros.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    print(f"Generated {out} ({len(b27)} b27, {len(phi)} phi, rks {rks:.4f})")


def generate_recent(config: Config, user: str, db_users: list[str], cdn: str) -> None:
    recent: list[dict] = []

    if config.arcaea:
        mgr = arcaea_create_manager(config)
        name_jp_map: dict[str, str | None] = {}
        name_en_map: dict[str, str] = {}
        for chart in mgr.chart_repo.all_charts():
            if chart.song_id not in name_jp_map:
                name_jp_map[chart.song_id] = chart.name_jp
                name_en_map[chart.song_id] = chart.name_en
        overrides = _load_arcaea_overrides()
        recent.extend(
            serialize_arcaea_recent_record(r, name_jp_map, name_en_map, overrides)
            for r in records_for_users(
                mgr, "arcaea_record", db_users, order=("[time]", "DESC"), limit=30
            )
        )

    if config.pjsk:
        mgr = pjsk_create_manager(config)
        asset_map = build_pjsk_asset_map(config.pjsk.musics_json_path)
        recent.extend(
            serialize_pjsk_recent_record(r, asset_map, cdn)
            for r in records_for_users(
                mgr, "pjsk_record", db_users, order=("[time]", "DESC"), limit=30
            )
        )

    if config.cytus2:
        mgr = cytus2_create_manager(config)
        cytus2_overrides = _load_cytus2_overrides()
        recent.extend(
            serialize_cytus2_recent_record(r, cytus2_overrides, DEFAULT_CYTUS2_CDN)
            for r in records_for_users(
                mgr, "cytus2_record", db_users, order=("[time]", "DESC"), limit=30
            )
        )

    if config.phigros:
        mgr = phigros_create_manager(config)
        recent.extend(
            serialize_phigros_recent_record(r, DEFAULT_PHIGROS_CDN)
            for r in records_for_users(
                mgr, "phigros_record", db_users, order=("[time]", "DESC"), limit=30
            )
        )

    recent.sort(key=lambda r: r["time"], reverse=True)
    data = {
        "user": user,
        "generated_at": int(time.time()),
        "recent": recent[:30],
    }

    out = DATA_DIR / "recent.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    print(f"Generated {out} ({len(data['recent'])} recent)")


def main():
    config, pages = load_config()
    user = pages.get("user", "unknown")
    db_users = page_db_users(pages, user)
    cdn = pages.get("pjsk_jacket_cdn", DEFAULT_PJSK_CDN)

    DATA_DIR.mkdir(exist_ok=True)

    if config.arcaea:
        generate_arcaea(config, user, db_users)
    if config.pjsk:
        generate_pjsk(config, user, db_users, cdn)
    if config.cytus2:
        generate_cytus2(config, user, db_users, DEFAULT_CYTUS2_CDN)
    if config.phigros:
        generate_phigros(config, user, db_users, DEFAULT_PHIGROS_CDN)
    if config.arcaea or config.pjsk or config.cytus2 or config.phigros:
        generate_recent(config, user, db_users, cdn)

    print("Done.")


if __name__ == "__main__":
    main()
