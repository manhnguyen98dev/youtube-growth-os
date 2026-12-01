"""Real photos/footage from libraries with a clear licence: NASA Image and Video Library (no key) and Pexels
(free API key). Results are normalised; imports always re-resolve the item by id on the server (never trust a
client-supplied download URL) and keep licence + attribution as provenance."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from app.errors import AppError, IntegrationNotConfigured

NASA_API = "https://images-api.nasa.gov"
PEXELS_API = "https://api.pexels.com"
NASA_LICENSE = ("NASA media — thường không có bản quyền (public domain tại Mỹ). Ghi nguồn NASA; không dùng logo NASA "
                "hay ngụ ý NASA bảo trợ.")
PEXELS_LICENSE = "Pexels License — dùng miễn phí, kể cả thương mại; nên ghi tên tác giả."
COPYRIGHT_HINT = re.compile(r"©|copyright|courtesy of|getty|reuters|\bAP\b|used with permission", re.I)


class StockError(AppError):
    status_code = 502
    code = "stock_media_error"


@dataclass
class StockItem:
    provider: str
    id: str
    kind: str                     # image | video
    title: str
    thumb_url: str | None
    source_url: str
    author: str | None
    license: str
    width: int | None = None
    height: int | None = None
    duration: float | None = None
    warnings: list[str] = field(default_factory=list)
    download_url: str | None = None   # server-side only

    def public(self) -> dict:
        d = asdict(self)
        d.pop("download_url", None)
        return d


def _get(url: str, *, headers: dict | None = None, params: dict | None = None, timeout: float = 30) -> httpx.Response:
    try:
        r = httpx.get(url, headers=headers or {}, params=params, timeout=timeout, follow_redirects=True)
    except httpx.HTTPError as e:
        raise StockError(f"Không kết nối được {url.split('/')[2]}: {type(e).__name__}") from e
    if r.status_code == 401:
        raise StockError("Key bị từ chối (401). Kiểm tra lại trong Cài đặt.", code="stock_unauthorized")
    if r.status_code >= 400:
        raise StockError(f"{url.split('/')[2]} lỗi {r.status_code}")
    return r


class NasaLibrary:
    name = "nasa"

    def _item(self, it: dict) -> StockItem | None:
        d = (it.get("data") or [{}])[0]
        if d.get("media_type") != "image":
            return None
        nid = d.get("nasa_id")
        text = " ".join(str(d.get(k) or "") for k in ("description", "photographer", "secondary_creator", "title"))
        warns = ["Mô tả có dấu hiệu bản quyền bên thứ ba, hãy kiểm tra trước khi dùng"] if COPYRIGHT_HINT.search(text) else []
        thumb = next((l["href"] for l in it.get("links", []) if l.get("render") == "image"), None)
        return StockItem("nasa", nid, "image", (d.get("title") or nid)[:200], thumb,
                         f"https://images.nasa.gov/details/{nid}", d.get("photographer") or d.get("center") or "NASA",
                         NASA_LICENSE, warnings=warns)

    def search(self, q: str, kind: str = "image", page: int = 1, orientation: str | None = None) -> list[StockItem]:
        if kind != "image":
            return []
        r = _get(f"{NASA_API}/search", params={"q": q, "media_type": "image", "page": page, "page_size": 24})
        items = [self._item(i) for i in r.json().get("collection", {}).get("items", [])]
        return [i for i in items if i]

    def resolve(self, item_id: str, kind: str = "image") -> StockItem:
        if not re.fullmatch(r"[A-Za-z0-9._\-]{1,120}", item_id):
            raise StockError("Mã ảnh NASA không hợp lệ", code="bad_id")
        r = _get(f"{NASA_API}/search", params={"nasa_id": item_id})
        items = [self._item(i) for i in r.json().get("collection", {}).get("items", [])]
        item = next((i for i in items if i and i.id == item_id), None)
        if item is None:
            raise StockError("Không tìm thấy ảnh NASA này", code="not_found")
        hrefs = [x.get("href", "") for x in _get(f"{NASA_API}/asset/{item_id}").json().get("collection", {}).get("items", [])]
        for suffix in ("~large.jpg", "~medium.jpg", "~orig.jpg", "~large.png", "~orig.png"):
            hit = next((h for h in hrefs if h.lower().endswith(suffix)), None)
            if hit:
                item.download_url = hit.replace("http://", "https://")
                break
        if not item.download_url:
            raise StockError("Ảnh NASA này không có file tải về phù hợp")
        return item


class Pexels:
    name = "pexels"

    def __init__(self, key: str):
        self.h = {"Authorization": key}

    def _photo(self, p: dict) -> StockItem:
        return StockItem("pexels", str(p["id"]), "image", (p.get("alt") or f"Pexels photo {p['id']}")[:200],
                         p.get("src", {}).get("medium"), p.get("url"), p.get("photographer"), PEXELS_LICENSE,
                         p.get("width"), p.get("height"), download_url=p.get("src", {}).get("large2x") or p.get("src", {}).get("original"))

    def _video(self, v: dict, want_portrait: bool | None = None) -> StockItem:
        files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("width")]
        files.sort(key=lambda f: abs((f.get("height") or 0) * (f.get("width") or 0) - 1920 * 1080))
        best = files[0] if files else {}
        return StockItem("pexels", str(v["id"]), "video", f"Pexels video {v['id']} — {v.get('user', {}).get('name', '')}"[:200],
                         v.get("image"), v.get("url"), v.get("user", {}).get("name"), PEXELS_LICENSE,
                         best.get("width") or v.get("width"), best.get("height") or v.get("height"), v.get("duration"),
                         download_url=best.get("link"))

    def search(self, q: str, kind: str = "image", page: int = 1, orientation: str | None = None) -> list[StockItem]:
        params = {"query": q, "per_page": 24, "page": page}
        if orientation:
            params["orientation"] = orientation
        if kind == "video":
            r = _get(f"{PEXELS_API}/videos/search", headers=self.h, params=params)
            return [self._video(v) for v in r.json().get("videos", [])]
        r = _get(f"{PEXELS_API}/v1/search", headers=self.h, params=params)
        return [self._photo(p) for p in r.json().get("photos", [])]

    def resolve(self, item_id: str, kind: str = "image") -> StockItem:
        if not item_id.isdigit():
            raise StockError("Mã Pexels không hợp lệ", code="bad_id")
        if kind == "video":
            return self._video(_get(f"{PEXELS_API}/videos/videos/{item_id}", headers=self.h).json())
        return self._photo(_get(f"{PEXELS_API}/v1/photos/{item_id}", headers=self.h).json())


_overrides: dict[str, object] = {}


def set_provider(name: str, p) -> None:
    if p is None:
        _overrides.pop(name, None)
    else:
        _overrides[name] = p


def get_provider(name: str):
    if name in _overrides:
        return _overrides[name]
    if name == "nasa":
        return NasaLibrary()
    if name == "pexels":
        from app.services import secrets
        key = secrets.get("pexels_api_key")
        if not key:
            raise IntegrationNotConfigured("Chưa có Pexels API key. Thêm trong Cài đặt.", code="pexels_not_configured")
        return Pexels(key)
    raise StockError("Nguồn không hỗ trợ", code="bad_provider")


ALLOWED_DOWNLOAD_HOSTS = re.compile(r"^https://([a-z0-9-]+\.)*(nasa\.gov|pexels\.com)/", re.I)


def download(url: str, out: Path, max_bytes: int = 500 * 1024 * 1024) -> Path:
    if not ALLOWED_DOWNLOAD_HOSTS.match(url):
        raise StockError("Nguồn tải về không nằm trong danh sách cho phép", code="bad_host")
    n = 0
    try:
        with httpx.stream("GET", url, timeout=120, follow_redirects=True) as r:
            if r.status_code >= 400:
                raise StockError(f"Tải file lỗi {r.status_code}")
            with out.open("wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    n += len(chunk)
                    if n > max_bytes:
                        raise StockError("File quá lớn")
                    f.write(chunk)
    except httpx.HTTPError as e:
        out.unlink(missing_ok=True)
        raise StockError(f"Tải file lỗi: {type(e).__name__}") from e
    return out
