"""
Generate Stage - Image generation
"""
import io
import logging
import os
from pathlib import Path
from typing import Dict

from ...utils import load_json
from ..paths import get_summary_checkpoint, get_plan_checkpoint, get_output_dir

logger = logging.getLogger(__name__)


def _parse_size(value: str | None, fallback: tuple[int, int]) -> tuple[int, int]:
    if not value:
        return fallback
    try:
        w_str, h_str = value.lower().split("x", 1)
        return int(w_str), int(h_str)
    except Exception:
        return fallback


def _pad_image_to_canvas(
    image_data: bytes,
    canvas_size: tuple[int, int],
    mime_type: str,
    safe_margin: float = 0.0,
) -> tuple[bytes, str]:
    """Letterbox image onto a fixed canvas size (no cropping)."""
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(image_data)) as img:
        if img.size == canvas_size and safe_margin <= 0:
            return image_data, mime_type

        if safe_margin > 0:
            safe_margin = max(0.0, min(safe_margin, 0.2))
            target_size = (
                max(1, int(canvas_size[0] * (1 - 2 * safe_margin))),
                max(1, int(canvas_size[1] * (1 - 2 * safe_margin))),
            )
        else:
            target_size = canvas_size

        resized = ImageOps.contain(img, target_size)
        background = Image.new("RGB", canvas_size, (255, 255, 255))
        offset = (
            (canvas_size[0] - resized.width) // 2,
            (canvas_size[1] - resized.height) // 2,
        )
        if resized.mode in ("RGBA", "LA"):
            background.paste(resized, offset, resized)
        else:
            background.paste(resized, offset)

        out = io.BytesIO()
        fmt = "PNG"
        if mime_type == "image/jpeg":
            fmt = "JPEG"
        elif mime_type == "image/webp":
            fmt = "WEBP"

        try:
            background.save(out, format=fmt)
        except Exception:
            logger.warning("Failed to pad image; returning original output")
            return image_data, mime_type

        return out.getvalue(), mime_type


async def run_generate_stage(base_dir: Path, config_dir: Path, config: Dict) -> Dict:
    """Stage 4: Generate images."""
    from paper2slides.summary import PaperContent, GeneralContent, TableInfo, FigureInfo, OriginalElements
    from paper2slides.generator import GenerationConfig, GenerationInput
    from paper2slides.generator.config import OutputType, PosterDensity, SlidesLength, StyleType
    from paper2slides.generator.content_planner import ContentPlan, Section, TableRef, FigureRef
    from paper2slides.generator.image_generator import ImageGenerator, save_images_as_pdf
    from paper2slides.generator.text_overlay import render_text_overlays
    
    plan_data = load_json(get_plan_checkpoint(config_dir))
    summary_data = load_json(get_summary_checkpoint(base_dir, config))
    if not plan_data or not summary_data:
        raise ValueError("Missing checkpoints.")
    
    content_type = plan_data.get("content_type", "paper")
    
    origin_data = plan_data["origin"]
    origin = OriginalElements(
        tables=[TableInfo(
            table_id=t["id"],
            caption=t.get("caption", ""),
            html_content=t.get("html", ""),
        ) for t in origin_data.get("tables", [])],
        figures=[FigureInfo(
            figure_id=f["id"],
            caption=f.get("caption"),
            image_path=f.get("path", ""),
        ) for f in origin_data.get("figures", [])],
        base_path=origin_data.get("base_path", ""),
    )
    
    plan_dict = plan_data["plan"]
    tables_index = {t.table_id: t for t in origin.tables}
    figures_index = {f.figure_id: f for f in origin.figures}
    
    sections = []
    for s in plan_dict.get("sections", []):
        sections.append(Section(
            id=s.get("id", ""),
            title=s.get("title", ""),
            section_type=s.get("type", "content"),
            content=s.get("content", ""),
            tables=[TableRef(**t) for t in s.get("tables", [])],
            figures=[FigureRef(**f) for f in s.get("figures", [])],
        ))
    
    plan = ContentPlan(
        output_type=plan_dict.get("output_type", "slides"),
        sections=sections,
        tables_index=tables_index,
        figures_index=figures_index,
        metadata=plan_dict.get("metadata", {}),
    )
    
    if content_type == "paper":
        content = PaperContent(**summary_data["content"])
    else:
        content = GeneralContent(**summary_data["content"])
    
    gen_config = GenerationConfig(
        output_type=OutputType(config.get("output_type", "slides")),
        poster_density=PosterDensity(config.get("poster_density", "medium")),
        slides_length=SlidesLength(config.get("slides_length", "medium")),
        style=StyleType(config.get("style", "academic")),
        custom_style=config.get("custom_style"),
    )
    gen_input = GenerationInput(config=gen_config, content=content, origin=origin)
    
    logger.info("Generating images...")
    
    # Prepare output directory
    output_subdir = get_output_dir(config_dir)
    output_subdir.mkdir(parents=True, exist_ok=True)
    ext_map = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
    
    output_type = config.get("output_type", "slides")
    generator = ImageGenerator()
    max_workers = config.get("max_workers", 1)
    text_overlay = os.getenv("RENDER_TEXT_OVERLAY", "false").lower() in ("1", "true", "yes")
    canvas_size = _parse_size(
        os.getenv("POSTER_CANVAS_SIZE") if output_type == "poster" else os.getenv("SLIDE_CANVAS_SIZE"),
        (1600, 900),
    )
    safe_margin = 0.0
    if output_type == "poster":
        try:
            safe_margin = float(os.getenv("POSTER_SAFE_MARGIN", "0.04"))
        except Exception:
            safe_margin = 0.04

    if text_overlay:
        images = generator.generate(plan, gen_input, max_workers=max_workers, save_callback=None)
        images = render_text_overlays(plan, images, gen_input.origin.base_path)
        for idx, img in enumerate(images):
            ext = ext_map.get(img.mime_type, ".png")
            filepath = output_subdir / f"{img.section_id}{ext}"
            with open(filepath, "wb") as f:
                f.write(img.image_data)
            logger.info(f"  [{idx+1}/{len(images)}] Saved: {filepath.name}")
    else:
        images = generator.generate(plan, gen_input, max_workers=max_workers, save_callback=None)
        padded_images = []
        for idx, img in enumerate(images):
            padded_data, padded_mime = _pad_image_to_canvas(
                img.image_data,
                canvas_size,
                img.mime_type,
                safe_margin=safe_margin,
            )
            padded_img = img
            if padded_data is not img.image_data or padded_mime != img.mime_type:
                padded_img = type(img)(section_id=img.section_id, image_data=padded_data, mime_type=padded_mime)
            padded_images.append(padded_img)
            ext = ext_map.get(padded_img.mime_type, ".png")
            filepath = output_subdir / f"{padded_img.section_id}{ext}"
            with open(filepath, "wb") as f:
                f.write(padded_img.image_data)
            logger.info(f"  [{idx+1}/{len(images)}] Saved: {filepath.name}")
        images = padded_images
    logger.info(f"  Generated {len(images)} images")
    
    # Generate PDF for slides
    if output_type == "slides" and len(images) > 1:
        pdf_path = output_subdir / "slides.pdf"
        save_images_as_pdf(images, str(pdf_path))
        logger.info(f"  Saved: slides.pdf")
    
    logger.info("")
    logger.info(f"Output: {output_subdir}")
    
    return {"output_dir": str(output_subdir), "num_images": len(images)}
