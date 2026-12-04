"""Small copies and blurs of uploaded photos.

The app uploads photos up to 2048px. Lists show them far smaller, so each photo
gets a WebP copy sized for a list, its dimensions (so the app can reserve the
right space) and a BlurHash to draw while it loads. Made by a Celery task once
an upload is verified; until then, and for files that can't be read, a photo
simply has no preview and the app shows the original.
"""

import io
import logging

from PIL import Image, ImageOps

from dating.models import MediaUpload
from dating.services import blurhash, media_storage

logger = logging.getLogger(__name__)

# Longest edge of the small copy: sharper than a 3x phone shows it, so it never looks soft
PREVIEW_EDGE = {
    "post_image": 1280,
    "profile_picture": 320,
    "bondmaker_profile_picture": 320,
}
WEBP_QUALITY = 86
BLUR_EDGE = 32
# Refuse to decode anything bigger: a small file can hold a huge picture
MAX_PIXELS = 50_000_000


def preview_key_for(key: str) -> str:
    return f"{key.rsplit('.', 1)[0]}_preview.webp"


def render(data: bytes, edge: int) -> dict:
    """{'data', 'width', 'height', 'blurhash'}; width and height are the original's, upright."""
    with Image.open(io.BytesIO(data)) as original:
        if original.width * original.height > MAX_PIXELS:
            raise ValueError("The picture is too large to decode")
        # JPEGs can be decoded straight to a smaller size, which saves most of the memory
        turned = original.getexif().get(0x0112, 1) in (5, 6, 7, 8)
        width, height = original.size[::-1] if turned else original.size
        original.draft("RGB", (edge, edge))
        image = ImageOps.exif_transpose(original)
        if image.mode in ("RGBA", "LA", "P", "PA"):
            # See-through areas would turn black
            image = image.convert("RGBA")
            page = Image.new("RGBA", image.size, "white")
            image = Image.alpha_composite(page, image)
        image = image.convert("RGB")

    image.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, "WEBP", quality=WEBP_QUALITY, method=4)

    tiny = image.copy()
    tiny.thumbnail((BLUR_EDGE, BLUR_EDGE))
    return {
        "data": out.getvalue(),
        "width": width,
        "height": height,
        "blurhash": blurhash.encode(tiny.tobytes(), *tiny.size),
    }


def make_preview(upload: MediaUpload) -> bool:
    """Make and store one upload's preview. False when it has none to make.

    Storage failures are raised so the task can try again.
    """
    edge = PREVIEW_EDGE.get(upload.purpose)
    if edge is None or upload.status != "ready" or upload.preview_key:
        return False
    data = media_storage.read_range(upload.object_key, 0, upload.size or upload.declared_size)
    try:
        preview = render(data, edge)
    except Exception:
        # Not a picture Pillow can read (HEIC, damaged): the original is shown instead
        logger.warning("No preview for upload %s", upload.pk, exc_info=True)
        return False

    key = preview_key_for(upload.object_key)
    media_storage.put(key, preview["data"], "image/webp")
    saved = MediaUpload.objects.filter(pk=upload.pk, status="ready").update(
        preview_key=key,
        width=preview["width"],
        height=preview["height"],
        blurhash=preview["blurhash"],
    )
    if not saved:
        # Deleted while the preview was being made
        media_storage.delete(key)
    return bool(saved)


def previews_for(refs) -> dict:
    """{ref: preview} for the refs that have one, in a single query."""
    keys = {media_storage.key_from_ref(ref) for ref in refs if media_storage.is_ref(ref)}
    if not keys:
        return {}
    rows = MediaUpload.objects.filter(object_key__in=keys, status="ready").exclude(preview_key="")
    return {
        media_storage.ref_for_key(key): {
            "url": media_storage.ref_for_key(preview_key),
            "width": width,
            "height": height,
            "blurhash": blur,
        }
        for key, preview_key, width, height, blur in rows.values_list(
            "object_key", "preview_key", "width", "height", "blurhash"
        )
    }
