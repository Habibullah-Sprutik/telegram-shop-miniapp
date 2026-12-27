import { useEffect, useRef, useState } from 'react';
import L from 'leaflet';
import { LocateFixed, Map, MapPin, Search } from 'lucide-react';
import type { GeocodeSuggestion } from '../types';
import { fetchGeocodeReverse, fetchGeocodeSearch } from '../lib/api';
import { hapticTap } from '../lib/telegram';

interface Props {
  value: string;
  onChange: (address: string) => void;
  placeholder?: string;
  required?: boolean;
  defaultOpenMap?: boolean;
}

const YANINO_CENTER: [number, number] = [59.9468, 30.5695];

const YANINO_STREETS: Array<{ short: string; full: string; lat: number; lon: number }> = [
  { short: 'ул. Голландская', full: 'пос. Янино-1, ул. Голландская, д. ', lat: 59.9439, lon: 30.5738 },
  { short: 'ул. Шоссейная', full: 'пос. Янино-1, ул. Шоссейная, д. ', lat: 59.9468, lon: 30.5695 },
  { short: 'ул. Новая', full: 'пос. Янино-1, ул. Новая, д. ', lat: 59.9485, lon: 30.5655 },
  { short: 'ул. Ясная', full: 'пос. Янино-1, ул. Ясная, д. ', lat: 59.9396, lon: 30.5835 },
  { short: 'ул. Кольцевая', full: 'пос. Янино-1, ул. Кольцевая, д. ', lat: 59.9498, lon: 30.5612 },
];

const PIN_ICON = L.divIcon({
  className: '',
  html: `<div style="width:30px;height:30px;border-radius:9999px;background:#FD4A01;border:3.5px solid #fff;box-shadow:0 6px 16px rgba(253,74,1,0.38);cursor:grab;"></div>`,
  iconSize: [30, 30],
  iconAnchor: [15, 15],
});

export function YaninoMapPicker({
  value,
  onChange,
  placeholder = 'Улица, дом, квартира (Янино-1)',
  required = false,
  defaultOpenMap = false,
}: Props) {
  const [showMap, setShowMap] = useState(defaultOpenMap);
  const [suggestions, setSuggestions] = useState<GeocodeSuggestion[]>([]);
  const [focused, setFocused] = useState(false);
  const [loadingGeo, setLoadingGeo] = useState(false);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const markerRef = useRef<L.Marker | null>(null);
  const skipForwardSearchRef = useRef(false);
  const coordsRef = useRef<[number, number]>(YANINO_CENTER);

  const flyMapTo = (lat: number, lon: number, zoom = 17) => {
    coordsRef.current = [lat, lon];
    if (markerRef.current) {
      markerRef.current.setLatLng([lat, lon]);
    }
    if (mapRef.current) {
      mapRef.current.flyTo([lat, lon], zoom, { duration: 0.45 });
    }
  };

  const reverseFromMap = async (lat: number, lon: number) => {
    coordsRef.current = [lat, lon];
    setLoadingGeo(true);
    try {
      const res = await fetchGeocodeReverse(lat, lon);
      if (res.label) {
        skipForwardSearchRef.current = true;
        onChange(res.label);
        setSuggestions([]);
      }
    } catch {
      // Пользователь может дописать номер дома вручную
    } finally {
      setLoadingGeo(false);
    }
  };

  // Прямой поиск по введённому тексту: подсказки + автоматический перелёт метки на карте
  useEffect(() => {
    if (skipForwardSearchRef.current) {
      skipForwardSearchRef.current = false;
      return;
    }

    const q = value.trim();
    if (q.length < 2) {
      setSuggestions([]);
      return;
    }

    let cancelled = false;
    const timer = window.setTimeout(() => {
      fetchGeocodeSearch(q)
        .then((items) => {
          if (cancelled) return;
          setSuggestions(items);
          if (items.length > 0) {
            const top = items[0];
            coordsRef.current = [top.lat, top.lon];
            if (mapRef.current && markerRef.current) {
              markerRef.current.setLatLng([top.lat, top.lon]);
              mapRef.current.flyTo([top.lat, top.lon], 16, { duration: 0.4 });
            }
          }
        })
        .catch(() => {
          if (!cancelled) setSuggestions([]);
        });
    }, 280);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [value]);

  // Инициализация карты Leaflet при открытии блока карты
  useEffect(() => {
    if (!showMap) {
      if (mapRef.current) {
        mapRef.current.remove();
        mapRef.current = null;
        markerRef.current = null;
      }
      return;
    }
    if (!containerRef.current || mapRef.current) return;

    const initialCenter = coordsRef.current;
    const map = L.map(containerRef.current, {
      center: initialCenter,
      zoom: 16,
      zoomControl: false,
      attributionControl: false,
    });

    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
    }).addTo(map);

    const marker = L.marker(initialCenter, { icon: PIN_ICON, draggable: true }).addTo(map);

    map.on('click', (ev: L.LeafletMouseEvent) => {
      hapticTap();
      const { lat, lng } = ev.latlng;
      marker.setLatLng([lat, lng]);
      void reverseFromMap(lat, lng);
    });

    marker.on('dragend', () => {
      hapticTap();
      const pos = marker.getLatLng();
      void reverseFromMap(pos.lat, pos.lng);
    });

    mapRef.current = map;
    markerRef.current = marker;

    window.setTimeout(() => {
      map.invalidateSize();
    }, 80);

    // Если адрес уже был вписан до открытия карты — сразу центрируемся по нему
    if (value.trim().length >= 3) {
      fetchGeocodeSearch(value.trim())
        .then((items) => {
          if (items.length > 0 && mapRef.current && markerRef.current) {
            markerRef.current.setLatLng([items[0].lat, items[0].lon]);
            mapRef.current.setView([items[0].lat, items[0].lon], 17);
          }
        })
        .catch(() => {});
    }

    return () => {
      map.remove();
      mapRef.current = null;
      markerRef.current = null;
    };
  }, [showMap]);

  const locateMe = () => {
    if (!navigator.geolocation) return;
    hapticTap();
    setLoadingGeo(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const lat = pos.coords.latitude;
        const lon = pos.coords.longitude;
        flyMapTo(lat, lon, 17);
        void reverseFromMap(lat, lon);
      },
      () => {
        setLoadingGeo(false);
      },
      { enableHighAccuracy: true, timeout: 7000 },
    );
  };

  const pickSuggestion = (s: GeocodeSuggestion) => {
    hapticTap();
    skipForwardSearchRef.current = true;
    onChange(s.label);
    setSuggestions([]);
    setFocused(false);
    flyMapTo(s.lat, s.lon, 17);
  };

  return (
    <div className="space-y-2 relative">
      <div className="flex gap-2">
        <div className="relative flex-1">
          <Search className="w-3.5 h-3.5 text-zinc-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            required={required}
            placeholder={placeholder}
            value={value}
            onFocus={() => setFocused(true)}
            onBlur={() => window.setTimeout(() => setFocused(false), 180)}
            onChange={(e) => onChange(e.target.value)}
            className="w-full pl-8 pr-3 py-2.5 rounded-xl bg-[#F7F6F4] text-sm text-zinc-900 placeholder:text-zinc-400 focus:outline-none focus:ring-2 focus:ring-[#FD4A01]/30"
          />
        </div>

        <button
          type="button"
          onClick={() => {
            hapticTap();
            setShowMap((v) => !v);
          }}
          className={`px-3 rounded-xl text-xs font-semibold flex items-center gap-1.5 shrink-0 transition press-card ${
            showMap
              ? 'bg-zinc-900 text-white'
              : 'bg-[#F7F6F4] text-zinc-700 hover:bg-zinc-200/70'
          }`}
        >
          <Map className="w-3.5 h-3.5" />
          <span>Карта</span>
        </button>
      </div>

      {/* Выпадающие живые подсказки улиц и домов */}
      {focused && suggestions.length > 0 && (
        <div className="bg-white rounded-2xl border border-zinc-200/80 shadow-lg divide-y divide-zinc-100 overflow-hidden z-20 relative animate-view-enter">
          {suggestions.map((s, idx) => (
            <button
              key={`${s.label}-${idx}`}
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => pickSuggestion(s)}
              className="w-full px-3.5 py-2.5 text-left text-xs text-zinc-800 hover:bg-[#FFF2EC] flex items-center gap-2 transition"
            >
              <MapPin className="w-3.5 h-3.5 text-[#FD4A01] shrink-0" />
              <span className="truncate">{s.label}</span>
            </button>
          ))}
        </div>
      )}

      {/* Интерактивная двусторонняя карта Янино-1 */}
      {showMap && (
        <div className="space-y-2 animate-view-enter">
          <div className="relative h-52 rounded-2xl overflow-hidden border border-zinc-200">
            <div ref={containerRef} className="w-full h-full z-0" />
            <div className="absolute top-2.5 left-2.5 z-[400] px-2.5 py-1 rounded-lg bg-white/92 backdrop-blur-xs text-[10px] font-medium text-zinc-600 shadow-2xs pointer-events-none">
              Нажмите на дом или перетащите метку
            </div>
            <button
              type="button"
              onClick={locateMe}
              className="absolute bottom-2.5 right-2.5 z-[400] px-3 py-1.5 rounded-xl bg-white/95 shadow-sm text-xs font-semibold text-zinc-800 flex items-center gap-1.5 active:scale-95 transition"
            >
              <LocateFixed className="w-3.5 h-3.5 text-[#FD4A01]" />
              <span>{loadingGeo ? 'Поиск...' : 'Где я'}</span>
            </button>
          </div>

          <div className="flex items-center gap-1.5 overflow-x-auto no-scrollbar pb-0.5">
            {YANINO_STREETS.map((st) => (
              <button
                key={st.short}
                type="button"
                onClick={() => {
                  hapticTap();
                  skipForwardSearchRef.current = true;
                  onChange(st.full);
                  flyMapTo(st.lat, st.lon, 16);
                }}
                className="shrink-0 px-2.5 py-1.5 rounded-lg bg-[#F7F6F4] hover:bg-zinc-200/70 text-[11px] font-medium text-zinc-700 flex items-center gap-1 transition"
              >
                <MapPin className="w-3 h-3 text-[#FD4A01]" />
                <span>{st.short}</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
