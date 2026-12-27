from io import BytesIO
from pathlib import Path
import uuid

from fastapi import HTTPException, UploadFile, status
from PIL import Image, ImageOps

from app.config import BACKEND_DIR

MAX_IMAGE_BYTES = 8 * 1024 * 1024  # 8 MB
MAX_PRODUCT_VIDEO_BYTES = 30 * 1024 * 1024  # 30 MB для коротких видеообзоров товара в каталоге
MAX_DIMENSION_PX = 1280
REVIEW_MAX_DIMENSION_PX = 1024
MAX_SOURCE_PIXELS = 36_000_000  # ~6000x6000: больше не раскладываем в память (защита от «бомб» из сжатых пикселей)


def delete_uploaded_file_safely(rel_url: str | None) -> bool:
    """Физически удаляет файл из backend/uploads/reviews/ (только отклонённые отзывы; фото товаров каталога не трогает)."""
    if not rel_url or not rel_url.startswith("/uploads/reviews/"):
        return False
    uploads_root = (BACKEND_DIR / "uploads" / "reviews").resolve()
    target = (BACKEND_DIR / rel_url.lstrip("/")).resolve()
    if not target.is_relative_to(uploads_root) or not target.is_file():
        return False
    try:
        target.unlink(missing_ok=True)
        return True
    except OSError:
        return False


async def save_validated_image(upload: UploadFile, subdir: str) -> str:
    """
    Безопасно проверяет, что загруженный файл — настоящее растровое изображение (JPEG/PNG/WEBP),
    очищает метаданные EXIF, уменьшает до разумного размера и сохраняет под случайным UUID-именем.
    Возвращает публичный относительный путь вида `/uploads/<subdir>/<uuid>.jpg`.
    """
    raw = await upload.read(MAX_IMAGE_BYTES + 1)
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Пустой файл изображения")
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Размер фото не должен превышать 8 МБ",
        )

    try:
        with Image.open(BytesIO(raw)) as img:
            img.verify()
        with Image.open(BytesIO(raw)) as img2:
            if img2.format not in ("JPEG", "PNG", "WEBP"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Поддерживаются только изображения JPG, PNG или WEBP",
                )
            if img2.width * img2.height > MAX_SOURCE_PIXELS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Разрешение фото слишком большое, уменьшите его и загрузите снова",
                )
            transposed = ImageOps.exif_transpose(img2)
            rgb = transposed.convert("RGB")
            max_dim = REVIEW_MAX_DIMENSION_PX if subdir == "reviews" else MAX_DIMENSION_PX
            jpeg_quality = 78 if subdir == "reviews" else 85
            rgb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

            target_dir: Path = BACKEND_DIR / "uploads" / subdir
            target_dir.mkdir(parents=True, exist_ok=True)
            filename = f"{uuid.uuid4().hex}.jpg"
            out_path = target_dir / filename
            rgb.save(out_path, format="JPEG", quality=jpeg_quality, optimize=True)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Файл повреждён или не является изображением",
        ) from exc

    return f"/uploads/{subdir}/{filename}"


async def save_validated_product_media(upload: UploadFile) -> str:
    """
    Загрузка медиафайла для карточки товара администратором:
    - изображения (JPG, PNG, WEBP до 8 МБ) -> сжимаются в оптимизированный JPEG;
    - короткие видеообзоры товара (MP4, MOV, WEBM до 30 МБ) -> проверяются по сигнатуре контейнера.
    """
    ext = Path(upload.filename or "").suffix.lower()
    ctype = (upload.content_type or "").lower()
    is_video_candidate = ext in {".mp4", ".mov", ".m4v", ".webm"} or ctype.startswith("video/")

    if not is_video_candidate:
        return await save_validated_image(upload, subdir="products")

    raw = await upload.read(MAX_PRODUCT_VIDEO_BYTES + 1)
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Пустой видеофайл")
    if len(raw) > MAX_PRODUCT_VIDEO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Размер видео товара не должен превышать 30 МБ",
        )

    is_webm = len(raw) >= 4 and raw[:4] == b"\x1a\x45\xdf\xa3"
    is_iso_bmff = len(raw) >= 12 and raw[4:8] == b"ftyp"
    if not (is_webm or is_iso_bmff):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Поддерживаются только видеофайлы MP4, MOV или WEBM",
        )

    if is_webm:
        out_ext = ".webm"
    elif ext == ".mov" and raw[8:12] == b"qt  ":
        out_ext = ".mov"
    else:
        out_ext = ".mp4"

    target_dir: Path = BACKEND_DIR / "uploads" / "products"
    target_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{out_ext}"
    (target_dir / filename).write_bytes(raw)
    return f"/uploads/products/{filename}"
