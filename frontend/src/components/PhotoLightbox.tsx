import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { ChevronLeft, ChevronRight, X } from 'lucide-react';

interface Props {
  photos: string[];
  initialIndex?: number;
  onClose: () => void;
}

export function PhotoLightbox({ photos, initialIndex = 0, onClose }: Props) {
  const [idx, setIdx] = useState(() =>
    Math.min(Math.max(0, initialIndex), Math.max(0, photos.length - 1)),
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
      if (e.key === 'ArrowLeft' && photos.length > 1) {
        setIdx((p) => (p - 1 + photos.length) % photos.length);
      }
      if (e.key === 'ArrowRight' && photos.length > 1) {
        setIdx((p) => (p + 1) % photos.length);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose, photos.length]);

  if (photos.length === 0) return null;

  return createPortal(
    <div
      className="fixed inset-0 z-[95] bg-black/90 backdrop-blur-xs flex flex-col items-center justify-between p-4 select-none"
      onClick={onClose}
    >
      <div
        className="w-full max-w-3xl flex items-center justify-between text-white pt-1"
        onClick={(e) => e.stopPropagation()}
      >
        <span className="text-xs font-semibold bg-white/15 px-3 py-1.5 rounded-full">
          {photos.length > 1 ? `Фото ${idx + 1} из ${photos.length}` : 'Просмотр фото'}
        </span>
        <button
          type="button"
          onClick={onClose}
          aria-label="Закрыть фото"
          className="w-9 h-9 rounded-full bg-white/15 hover:bg-white/25 flex items-center justify-center text-white transition"
        >
          <X className="w-5 h-5" />
        </button>
      </div>

      <div
        className="relative flex-1 w-full max-w-3xl flex items-center justify-center my-2"
        onClick={(e) => e.stopPropagation()}
      >
        {photos.length > 1 && (
          <button
            type="button"
            onClick={() => setIdx((p) => (p - 1 + photos.length) % photos.length)}
            className="absolute left-1 sm:left-3 z-10 w-10 h-10 rounded-full bg-black/55 hover:bg-black/75 text-white flex items-center justify-center"
          >
            <ChevronLeft className="w-5 h-5" />
          </button>
        )}

        <img
          src={photos[idx]}
          alt={`Фото ${idx + 1}`}
          className="max-w-full max-h-[76dvh] object-contain rounded-2xl shadow-2xl"
        />

        {photos.length > 1 && (
          <button
            type="button"
            onClick={() => setIdx((p) => (p + 1) % photos.length)}
            className="absolute right-1 sm:right-3 z-10 w-10 h-10 rounded-full bg-black/55 hover:bg-black/75 text-white flex items-center justify-center"
          >
            <ChevronRight className="w-5 h-5" />
          </button>
        )}
      </div>

      {photos.length > 1 ? (
        <div
          className="flex items-center gap-2 pb-2 overflow-x-auto max-w-full"
          onClick={(e) => e.stopPropagation()}
        >
          {photos.map((url, i) => (
            <button
              key={url + i}
              type="button"
              onClick={() => setIdx(i)}
              className={`w-12 h-12 rounded-xl overflow-hidden border-2 shrink-0 transition ${
                i === idx ? 'border-[#FD4A01] scale-105' : 'border-transparent opacity-60'
              }`}
            >
              <img src={url} alt="" className="w-full h-full object-cover" />
            </button>
          ))}
        </div>
      ) : (
        <div className="h-4" />
      )}
    </div>,
    document.body,
  );
}
