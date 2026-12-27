from typing import Any

from fastapi import APIRouter, Query
import httpx

from app.database import normalize_ru

router = APIRouter(prefix="/api/geocode", tags=["geocode"])

# Встроенный справочник основных улиц и ЖК пос. Янино-1 для мгновенного отклика даже при задержках внешнего OSM
YANINO_LOCAL_PLACES: list[dict[str, Any]] = [
    {"label": "пос. Янино-1, ул. Голландская", "lat": 59.9439, "lon": 30.5738},
    {"label": "пос. Янино-1, ул. Шоссейная", "lat": 59.9468, "lon": 30.5695},
    {"label": "пос. Янино-1, ул. Новая", "lat": 59.9485, "lon": 30.5655},
    {"label": "пос. Янино-1, ул. Ясная", "lat": 59.9396, "lon": 30.5835},
    {"label": "пос. Янино-1, ул. Кольцевая", "lat": 59.9498, "lon": 30.5612},
    {"label": "пос. Янино-1, ул. Ветряных Мельниц", "lat": 59.9469, "lon": 30.5782},
    {"label": "пос. Янино-1, ул. Оранжерейная", "lat": 59.9422, "lon": 30.5688},
    {"label": "пос. Янино-1, ул. Военный городок", "lat": 59.9476, "lon": 30.5564},
    {"label": "пос. Янино-1, ЖК Ясно.Янино", "lat": 59.9392, "lon": 30.5844},
    {"label": "пос. Янино-1, ЖК Янинский Каскад", "lat": 59.9472, "lon": 30.5761},
    {"label": "пос. Янино-1, ЖК Брусничный", "lat": 59.9502, "lon": 30.5668},
]

_SEARCH_CACHE: dict[str, list[dict[str, Any]]] = {}
_REVERSE_CACHE: dict[str, dict[str, Any]] = {}

OSM_HEADERS = {
    "User-Agent": "OrexaYaninoShop/1.0 (local delivery geocoder)",
    "Accept-Language": "ru",
}


def _format_osm_address(addr: dict[str, Any], fallback_display: str = "") -> str:
    settlement = (
        addr.get("village")
        or addr.get("town")
        or addr.get("suburb")
        or addr.get("hamlet")
        or addr.get("city")
        or "пос. Янино-1"
    )
    if "янино" in settlement.lower():
        settlement = "пос. Янино-1"

    road = addr.get("road") or addr.get("pedestrian") or addr.get("residential") or ""
    house = addr.get("house_number") or ""

    parts = [settlement]
    if road:
        parts.append(road)
    if house:
        parts.append(f"д. {house}")

    if len(parts) > 1:
        return ", ".join(parts)
    if fallback_display:
        short = ", ".join(p.strip() for p in fallback_display.split(",")[:3])
        return short
    return settlement


@router.get("/search")
async def geocode_search(q: str = Query(min_length=2, max_length=200)) -> list[dict[str, Any]]:
    clean_q = q.strip()
    cache_key = normalize_ru(clean_q)
    if cache_key in _SEARCH_CACHE:
        return _SEARCH_CACHE[cache_key]

    results: list[dict[str, Any]] = []

    # 1. Запрос к Nominatim с приоритетом на Янино-1 и Всеволожский район / СПб
    search_query = clean_q if "янино" in cache_key else f"Янино-1, {clean_q}"
    try:
        async with httpx.AsyncClient(timeout=4.0, headers=OSM_HEADERS) as client:
            resp = await client.get(
                "https://nominatim.openstreetmap.org/search",
                params={
                    "format": "jsonv2",
                    "addressdetails": 1,
                    "limit": 6,
                    "countrycodes": "ru",
                    "viewbox": "30.48,59.99,30.66,59.90",
                    "bounded": 0,
                    "q": search_query,
                },
            )
            if resp.status_code == 200:
                rows = resp.json()
                seen_labels: set[str] = set()
                for row in rows:
                    addr = row.get("address") or {}
                    label = _format_osm_address(addr, str(row.get("display_name") or ""))
                    if label not in seen_labels:
                        seen_labels.add(label)
                        results.append(
                            {
                                "label": label,
                                "lat": float(row["lat"]),
                                "lon": float(row["lon"]),
                            }
                        )
    except Exception:
        # Переходим на локальный справочник улиц Янино-1
        pass

    # 2. Дополняем мгновенными совпадениями из локального справочника улиц Янино-1
    existing_labels = {r["label"] for r in results}
    tokens = [t for t in cache_key.replace("ул.", "").replace("д.", "").split() if len(t) >= 2 and t != "янино-1" and t != "пос."]
    for place in YANINO_LOCAL_PLACES:
        norm_place = normalize_ru(place["label"])
        if not tokens or any(tok in norm_place for tok in tokens):
            if place["label"] not in existing_labels:
                results.append(place)
                existing_labels.add(place["label"])
        if len(results) >= 6:
            break

    if len(_SEARCH_CACHE) > 500:
        _SEARCH_CACHE.clear()
    _SEARCH_CACHE[cache_key] = results[:6]
    return results[:6]


@router.get("/reverse")
async def geocode_reverse(lat: float = Query(...), lon: float = Query(...)) -> dict[str, Any]:
    cache_key = f"{lat:.5f},{lon:.5f}"
    if cache_key in _REVERSE_CACHE:
        return _REVERSE_CACHE[cache_key]

    try:
        async with httpx.AsyncClient(timeout=4.0, headers=OSM_HEADERS) as client:
            resp = await client.get(
                "https://nominatim.openstreetmap.org/reverse",
                params={
                    "format": "jsonv2",
                    "lat": lat,
                    "lon": lon,
                    "zoom": 18,
                    "addressdetails": 1,
                },
            )
            if resp.status_code == 200:
                data = resp.json()
                addr = data.get("address") or {}
                label = _format_osm_address(addr, str(data.get("display_name") or ""))
                result = {"label": label, "lat": lat, "lon": lon}
                if len(_REVERSE_CACHE) > 500:
                    _REVERSE_CACHE.clear()
                _REVERSE_CACHE[cache_key] = result
                return result
    except Exception:
        pass

    return {"label": "пос. Янино-1, ", "lat": lat, "lon": lon}
