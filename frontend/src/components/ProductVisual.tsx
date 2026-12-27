import { Flame, Leaf, Nut, Play, Sparkles, Sun } from 'lucide-react';
import { isVideoMediaUrl } from '../lib/format';

interface Props {
  categorySlug: string;
  name: string;
  images: string[];
  className?: string;
}

const CATEGORY_THEMES: Record<string, { bg: string; iconColor: string; label: string }> = {
  'dried-fruits': { bg: 'from-[#FFF4EB] to-[#FDE6D2]', iconColor: 'text-[#D95B16]', label: 'Сухофрукты' },
  nuts: { bg: 'from-[#FAF3EB] to-[#F1E2CE]', iconColor: 'text-[#9A632E]', label: 'Орехи' },
  candied: { bg: 'from-[#FFF7E8] to-[#FCE9C2]', iconColor: 'text-[#D97706]', label: 'Цукаты' },
  spices: { bg: 'from-[#FDF0ED] to-[#F9DBD3]', iconColor: 'text-[#C2410C]', label: 'Специи' },
  'honey-seeds-tea': { bg: 'from-[#F6F7EE] to-[#E6EAD3]', iconColor: 'text-[#5C7A29]', label: 'Мёд и чай' },
};

export function ProductVisual({ categorySlug, name, images, className = '' }: Props) {
  if (images.length > 0) {
    const firstPhoto = images.find((u) => !isVideoMediaUrl(u));
    const hasVideo = images.some((u) => isVideoMediaUrl(u));
    if (firstPhoto) {
      return (
        <div className="relative w-full h-full">
          <img
            src={firstPhoto}
            alt={name}
            loading="lazy"
            className={`w-full h-full object-cover ${className}`}
          />
          {hasVideo && (
            <span className="absolute bottom-2 right-2 px-1.5 py-0.5 rounded-md bg-black/65 text-white text-[9px] font-semibold flex items-center gap-0.5 pointer-events-none">
              <Play className="w-2.5 h-2.5 fill-white" />
              <span>Видео</span>
            </span>
          )}
        </div>
      );
    }
    return (
      <div className="relative w-full h-full bg-zinc-900">
        <video
          src={images[0]}
          muted
          playsInline
          preload="metadata"
          className={`w-full h-full object-cover ${className}`}
        />
        <span className="absolute bottom-2 right-2 px-1.5 py-0.5 rounded-md bg-black/65 text-white text-[9px] font-semibold flex items-center gap-0.5 pointer-events-none">
          <Play className="w-2.5 h-2.5 fill-white" />
          <span>Видео</span>
        </span>
      </div>
    );
  }

  const theme = CATEGORY_THEMES[categorySlug] ?? {
    bg: 'from-[#F5F4F0] to-[#EAE7DF]',
    iconColor: 'text-[#FD4A01]',
    label: 'OREXA',
  };

  const renderIcon = () => {
    switch (categorySlug) {
      case 'nuts':
        return <Nut className={`w-9 h-9 stroke-[1.6] ${theme.iconColor}`} />;
      case 'spices':
        return <Flame className={`w-9 h-9 stroke-[1.6] ${theme.iconColor}`} />;
      case 'honey-seeds-tea':
        return <Leaf className={`w-9 h-9 stroke-[1.6] ${theme.iconColor}`} />;
      case 'candied':
        return <Sparkles className={`w-9 h-9 stroke-[1.6] ${theme.iconColor}`} />;
      default:
        return <Sun className={`w-9 h-9 stroke-[1.6] ${theme.iconColor}`} />;
    }
  };

  return (
    <div
      className={`w-full h-full bg-gradient-to-br ${theme.bg} flex flex-col items-center justify-center p-4 select-none ${className}`}
    >
      <div className="w-16 h-16 rounded-2xl bg-white/75 backdrop-blur-xs shadow-2xs flex items-center justify-center mb-2">
        {renderIcon()}
      </div>
      <span className="text-[11px] font-medium tracking-wide uppercase text-zinc-500/90">
        {theme.label}
      </span>
    </div>
  );
}
