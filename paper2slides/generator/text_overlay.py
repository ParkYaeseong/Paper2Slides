"""
Text overlay rendering for slides/posters.

Renders accurate text on top of generated background images to avoid OCR errors.
"""
from __future__ import annotations

import io
import os
import re
from pathlib import Path
from typing import List, Tuple

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .content_planner import ContentPlan, Section
from .image_generator import GeneratedImage


_PRIMARY = (37, 99, 235)   # blue-600
_TEXT = (15, 23, 42)       # slate-900
_MUTED = (51, 65, 85)      # slate-700
_CARD = (255, 255, 255, 230)


def _parse_size(value: str | None, fallback: Tuple[int, int]) -> Tuple[int, int]:
    if not value:
        return fallback
    try:
        w_str, h_str = value.lower().split("x", 1)
        return int(w_str), int(h_str)
    except Exception:
        return fallback


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    # Try common fonts in slim images; fallback to default if not found.
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> List[str]:
    words = text.split()
    lines: List[str] = []
    current: List[str] = []
    for word in words:
        test = (" ".join(current + [word])).strip()
        if not test:
            continue
        if draw.textlength(test, font=font) <= max_width:
            current.append(word)
        else:
            if current:
                lines.append(" ".join(current))
            current = [word]
    if current:
        lines.append(" ".join(current))
    return lines


def _wrap_paragraphs(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> List[str]:
    paragraphs = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    lines: List[str] = []
    for para in paragraphs:
        wrapped = _wrap_text(draw, para, font, max_width)
        lines.extend(wrapped)
        lines.append("")  # blank line between paragraphs
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _fit_text_block(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_height: int,
    start_size: int,
    min_size: int,
) -> Tuple[ImageFont.ImageFont, List[str]]:
    size = start_size
    while size >= min_size:
        font = _load_font(size=size, bold=False)
        lines = _wrap_paragraphs(draw, text, font, max_width)
        ascent, descent = font.getmetrics()
        line_height = ascent + descent + max(2, int(size * 0.15))
        height = line_height * max(1, len(lines))
        if height <= max_height:
            return font, lines
        size -= 2
    font = _load_font(size=min_size, bold=False)
    lines = _wrap_paragraphs(draw, text, font, max_width)
    # Truncate if still too long
    ascent, descent = font.getmetrics()
    line_height = ascent + descent + max(2, int(min_size * 0.15))
    max_lines = max(1, max_height // line_height)
    if len(lines) > max_lines:
        lines = lines[: max_lines]
        if lines:
            lines[-1] = lines[-1].rstrip(".") + "..."
    return font, lines


def _fit_title(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_size: int,
    min_size: int,
) -> ImageFont.ImageFont:
    size = max_size
    while size >= min_size:
        font = _load_font(size=size, bold=True)
        if draw.textlength(text, font=font) <= max_width:
            return font
        size -= 2
    return _load_font(size=min_size, bold=True)


def _prepare_canvas(image_data: bytes, canvas_size: Tuple[int, int]) -> Image.Image:
    base = Image.open(io.BytesIO(image_data))
    # Pad to target size to preserve full background
    canvas = ImageOps.pad(base, canvas_size, color=(255, 255, 255))
    return canvas.convert("RGBA")


def _draw_slide(
    canvas: Image.Image,
    section: Section,
    plan: ContentPlan,
    base_path: str,
) -> Image.Image:
    w, h = canvas.size
    margin = int(w * 0.05)
    gap = int(w * 0.03)
    header_h = int(h * 0.16)

    # Figure column
    fig_refs = plan.get_section_figures(section)
    fig_paths: List[Path] = []
    for fig_info, _focus in fig_refs:
        img_path = Path(base_path) / fig_info.image_path if base_path else Path(fig_info.image_path)
        if img_path.exists():
            fig_paths.append(img_path)
    has_figures = bool(fig_paths)
    fig_col_w = int(w * 0.34) if has_figures else 0
    text_col_w = w - 2 * margin - (fig_col_w + gap if has_figures else 0)

    # Overlay cards for readability
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    o_draw = ImageDraw.Draw(overlay)
    title_box = (margin, margin, w - margin, margin + header_h)
    body_box = (margin, margin + header_h + gap, margin + text_col_w, h - margin)
    o_draw.rounded_rectangle(title_box, radius=20, fill=_CARD)
    o_draw.rounded_rectangle(body_box, radius=20, fill=_CARD)
    canvas = Image.alpha_composite(canvas, overlay)

    draw = ImageDraw.Draw(canvas)
    # Title
    title_font = _fit_title(draw, section.title or "Slide", text_col_w - 20, max_size=int(h * 0.06), min_size=22)
    draw.text((margin + 12, margin + 8), section.title or "Slide", font=title_font, fill=_TEXT)

    # Body text
    body_top = margin + header_h + gap + 10
    body_left = margin + 12
    body_right = margin + text_col_w - 12
    body_height = h - margin - body_top
    body_font, body_lines = _fit_text_block(
        draw,
        section.content or "",
        max_width=body_right - body_left,
        max_height=body_height,
        start_size=int(h * 0.032),
        min_size=14,
    )
    ascent, descent = body_font.getmetrics()
    line_height = ascent + descent + max(2, int(body_font.size * 0.15))
    y = body_top
    for line in body_lines:
        if line == "":
            y += int(line_height * 0.7)
            continue
        draw.text((body_left, y), line, font=body_font, fill=_MUTED)
        y += line_height

    # Figures on the right
    if has_figures:
        fig_x = margin + text_col_w + gap
        fig_y = margin + header_h + gap
        available_h = h - fig_y - margin
        per_h = (available_h - gap * (len(fig_paths) - 1)) / max(1, len(fig_paths))
        for fig_path in fig_paths:
            try:
                fig_img = Image.open(fig_path)
                fig_img = ImageOps.contain(fig_img, (fig_col_w, int(per_h)))
                # Card background
                card = Image.new("RGBA", (fig_col_w, int(per_h)), (255, 255, 255, 220))
                card_draw = ImageDraw.Draw(card)
                card_draw.rounded_rectangle((0, 0, fig_col_w, int(per_h)), radius=16, fill=(255, 255, 255, 220))
                canvas.paste(card, (int(fig_x), int(fig_y)), card)
                # Center image
                fx = int(fig_x + (fig_col_w - fig_img.width) / 2)
                fy = int(fig_y + (per_h - fig_img.height) / 2)
                canvas.paste(fig_img, (fx, fy))
            except Exception:
                pass
            fig_y += per_h + gap

    return canvas


def _draw_poster(canvas: Image.Image, plan: ContentPlan, base_path: str) -> Image.Image:
    w, h = canvas.size
    margin = int(w * 0.05)
    header_h = int(h * 0.16)

    # Use first section as title block
    sections = plan.sections
    title_section = sections[0] if sections else None
    body_sections = sections[1:] if len(sections) > 1 else []

    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    o_draw = ImageDraw.Draw(overlay)
    o_draw.rectangle((0, 0, w, header_h), fill=(*_PRIMARY, 255))
    canvas = Image.alpha_composite(canvas, overlay)
    draw = ImageDraw.Draw(canvas)

    # Title text
    if title_section:
        title_font = _fit_title(draw, title_section.title or "Poster", w - 2 * margin, max_size=int(h * 0.07), min_size=26)
        draw.text((margin, int(header_h * 0.18)), title_section.title or "Poster", font=title_font, fill=(255, 255, 255))
        subtitle = title_section.content or ""
        if subtitle:
            sub_font = _load_font(size=max(16, int(h * 0.028)), bold=False)
            sub_lines = _wrap_text(draw, subtitle, sub_font, w - 2 * margin)
            if sub_lines:
                draw.text((margin, int(header_h * 0.62)), sub_lines[0][:160], font=sub_font, fill=(235, 245, 255))

    # Body columns
    body_top = header_h + margin
    body_bottom = h - margin
    body_h = body_bottom - body_top
    col_count = 3
    col_gap = int(w * 0.03)
    col_w = (w - 2 * margin - col_gap * (col_count - 1)) // col_count
    col_x = [margin + i * (col_w + col_gap) for i in range(col_count)]
    col_y = [body_top for _ in range(col_count)]

    title_size = max(18, int(h * 0.032))
    body_size = max(14, int(h * 0.022))
    title_font = _load_font(size=title_size, bold=True)
    body_font = _load_font(size=body_size, bold=False)
    ascent, descent = body_font.getmetrics()
    line_height = ascent + descent + max(2, int(body_font.size * 0.15))

    for section in body_sections:
        lines = _wrap_paragraphs(draw, section.content or "", body_font, col_w)
        text_height = line_height * max(1, len(lines))
        fig_refs = plan.get_section_figures(section)
        has_fig = bool(fig_refs)
        fig_h_max = int(body_h * 0.2)
        fig_h = fig_h_max if has_fig else 0
        section_height = title_font.size + 8 + text_height + (fig_h + 12 if has_fig else 0) + int(line_height * 0.8)

        # Choose column with the most available space
        available = [body_bottom - y for y in col_y]
        idx = max(range(col_count), key=lambda i: available[i])
        x = col_x[idx]
        y = col_y[idx]
        available_height = body_bottom - y

        # Trim content if needed to fit available space
        extra = fig_h + 12 if has_fig else 0
        min_block = title_font.size + 8 + line_height
        if available_height < min_block:
            continue

        max_text_height = available_height - title_font.size - 8 - extra - int(line_height * 0.8)
        if max_text_height < line_height:
            max_text_height = line_height
        max_lines = max(1, max_text_height // line_height)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            if lines:
                lines[-1] = lines[-1].rstrip(".") + "..."

        # Section title
        draw.text((x, y), section.title or "", font=title_font, fill=_TEXT)
        y += title_font.size + 8

        # Body text
        for line in lines:
            if line == "":
                y += int(line_height * 0.7)
                continue
            if y + line_height > body_bottom:
                break
            draw.text((x, y), line, font=body_font, fill=_MUTED)
            y += line_height

        # Optional first figure (only if space)
        if has_fig and y + fig_h + 6 < body_bottom:
            fig_info, _focus = fig_refs[0]
            fig_path = Path(base_path) / fig_info.image_path if base_path else Path(fig_info.image_path)
            if fig_path.exists():
                try:
                    fig_img = Image.open(fig_path)
                    fig_img = ImageOps.contain(fig_img, (col_w, fig_h_max))
                    canvas.paste(fig_img, (x, y + 6))
                    y += fig_img.height + 12
                except Exception:
                    pass

        y += int(line_height * 0.8)
        col_y[idx] = y

    return canvas


def render_text_overlays(plan: ContentPlan, images: List[GeneratedImage], base_path: str) -> List[GeneratedImage]:
    if not images:
        return images

    slide_size = _parse_size(os.getenv("SLIDE_CANVAS_SIZE"), (1600, 900))
    poster_size = _parse_size(os.getenv("POSTER_CANVAS_SIZE"), (1600, 900))

    results: List[GeneratedImage] = []
    section_map = {s.id: s for s in plan.sections}

    if plan.output_type == "poster":
        base = images[0]
        canvas = _prepare_canvas(base.image_data, poster_size)
        canvas = _draw_poster(canvas, plan, base_path)
        out = io.BytesIO()
        canvas.convert("RGB").save(out, format="PNG")
        results.append(GeneratedImage(section_id=base.section_id, image_data=out.getvalue(), mime_type="image/png"))
        return results

    for img in images:
        section = section_map.get(img.section_id)
        if not section:
            results.append(img)
            continue
        canvas = _prepare_canvas(img.image_data, slide_size)
        canvas = _draw_slide(canvas, section, plan, base_path)
        out = io.BytesIO()
        canvas.convert("RGB").save(out, format="PNG")
        results.append(GeneratedImage(section_id=img.section_id, image_data=out.getvalue(), mime_type="image/png"))
    return results
