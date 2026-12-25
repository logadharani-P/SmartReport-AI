"""Direct raster image conversions using Pillow (no OCR)."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageOps

from app.converters.common import ConversionContext, ConversionError


def _load_first_frame(path: Path) -> Image.Image:
    try:
        with Image.open(path) as img:
            try:
                img.seek(0)
            except Exception:
                pass
            img.load()
            transposed = ImageOps.exif_transpose(img)
            # exif_transpose may return the same object; copy so the file handle can close.
            return transposed.copy()
    except Exception as exc:
        raise ConversionError("The image could not be read. It may be corrupt.") from exc


def _flatten_on_white(img: Image.Image) -> Image.Image:
    """Convert any image mode to RGB, compositing transparency onto white."""
    if img.mode == "RGB":
        return img
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return img.convert("RGB")


def image_to_image(ctx: ConversionContext) -> Path:
    ctx.progress(30, "Decoding source image")
    img = _load_first_frame(ctx.source_path)
    if ctx.src_format == "tiff":
        ctx.warn("Only the first frame of the multi-page TIFF was converted.")
    dst = ctx.dst_format
    out_path = ctx.workdir / f"image.{dst}"
    ctx.progress(60, f"Encoding {dst.upper()} image")
    try:
        if dst == "jpg":
            rgb = _flatten_on_white(img)
            rgb.save(str(out_path), "JPEG", quality=95, optimize=True)
        elif dst == "png":
            work = img if img.mode in ("RGB", "RGBA", "L", "LA", "P", "1") else img.convert("RGBA")
            if work.mode == "CMYK":
                work = work.convert("RGB")
            work.save(str(out_path), "PNG", optimize=True)
        elif dst == "webp":
            work = img if img.mode in ("RGB", "RGBA") else _flatten_on_white(img)
            if work.mode == "RGB":
                work.save(str(out_path), "WEBP", quality=92, method=4)
            else:
                work.save(str(out_path), "WEBP", quality=92, method=4)
        else:
            raise ConversionError("Unsupported image output format.")
    except ConversionError:
        raise
    except Exception as exc:
        raise ConversionError("The image could not be converted to the requested format.") from exc
    finally:
        try:
            img.close()
        except Exception:
            pass
    ctx.progress(85, "Validating generated image")
    return out_path


def image_to_pdf(ctx: ConversionContext) -> Path:
    ctx.progress(30, "Decoding source image")
    img = _load_first_frame(ctx.source_path)
    if ctx.src_format == "tiff":
        ctx.warn("Only the first frame of the multi-page TIFF was embedded in the PDF.")
    ctx.progress(55, "Embedding image into PDF")
    out_path = ctx.workdir / "image.pdf"
    try:
        rgb = _flatten_on_white(img)
        try:
            rgb.save(str(out_path), "PDF", resolution=150.0, title=ctx.source_path.stem)
        except Exception as exc:
            raise ConversionError("The image could not be embedded into a PDF.") from exc
    finally:
        try:
            rgb.close()
            img.close()
        except Exception:
            pass
    ctx.progress(85, "Validating generated PDF")
    return out_path
