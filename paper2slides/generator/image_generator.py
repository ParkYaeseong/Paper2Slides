"""
Image Generator

Generate poster/slides images from ContentPlan.
"""
import os
import json
import base64
import time
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional
import requests
from openai import OpenAI
from concurrent.futures import ThreadPoolExecutor, as_completed
from uuid import uuid4

from .config import GenerationInput
from .content_planner import ContentPlan, Section
from ..llm import DEFAULT_GEMINI_TEXT_MODEL, create_text_gemini_client
from ..prompts.image_generation import (
    STYLE_PROCESS_PROMPT,
    FORMAT_POSTER,
    FORMAT_SLIDE,
    POSTER_STYLE_HINTS,
    SLIDE_STYLE_HINTS,
    SLIDE_LAYOUTS_ACADEMIC,
    SLIDE_LAYOUTS_DORAEMON,
    SLIDE_LAYOUTS_DEFAULT,
    SLIDE_COMMON_STYLE_RULES,
    POSTER_COMMON_STYLE_RULES,
    POSTER_SAFE_AREA_HINT,
    VISUALIZATION_HINTS,
    CONSISTENCY_HINT,
    SLIDE_FIGURE_HINT,
    POSTER_FIGURE_HINT,
)

NO_TEXT_HINT = (
    "IMPORTANT: Do NOT render any text, letters, numbers, or equations. "
    "Leave clean blank areas for text and labels to be added later. "
    "Use abstract shapes/icons only. No people or medical imagery."
)
_usage_tracker = None


@dataclass
class GeneratedImage:
    """Generated image result."""
    section_id: str
    image_data: bytes
    mime_type: str


@dataclass
class ProcessedStyle:
    """Processed custom style from LLM."""
    style_name: str       # e.g., "Cyberpunk sci-fi style with high-tech aesthetic"
    color_tone: str       # e.g., "dark background with neon accents"
    special_elements: str # e.g., "Characters appear as guides" or ""
    decorations: str      # e.g., "subtle grid pattern" or ""
    valid: bool
    error: Optional[str] = None


class _NoOpUsageTracker:
    def track_event(self, payload) -> None:
        return None

    def track_openai_response(self, **kwargs) -> None:
        return None

    def track_gemini_response(self, **kwargs) -> None:
        return None


def _get_usage_tracker():
    global _usage_tracker
    if _usage_tracker is not None:
        return _usage_tracker

    try:
        from kbf_llm_usage import KbfLlmUsageClient
    except ImportError:
        _usage_tracker = _NoOpUsageTracker()
    else:
        _usage_tracker = KbfLlmUsageClient.from_env(
            service_id="paper2slides",
            service_name="Paper2Slides",
        )
    return _usage_tracker


def _build_request_id(prefix: str) -> str:
    return f"{prefix}-{uuid4()}"


def process_custom_style(user_style: str, client=None, model: str = None) -> ProcessedStyle:
    """Process user's custom style request with LLM."""
    model = model or os.getenv("LLM_MODEL", DEFAULT_GEMINI_TEXT_MODEL)
    client = client or create_text_gemini_client()
    
    try:
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": STYLE_PROCESS_PROMPT.format(user_style=user_style)}],
            response_format={"type": "json_object"},
        )
        result = json.loads(response.choices[0].message.content)
        return ProcessedStyle(
            style_name=result.get("style_name", ""),
            color_tone=result.get("color_tone", ""),
            special_elements=result.get("special_elements", ""),
            decorations=result.get("decorations", ""),
            valid=result.get("valid", False),
            error=result.get("error"),
        )
    except Exception as e:
        return ProcessedStyle(style_name="", color_tone="", special_elements="", decorations="", valid=False, error=str(e))


class ImageGenerator:
    """Generate poster/slides images from ContentPlan."""
    
    def __init__(
        self,
        api_key: str = None,
        base_url: str = None,
        model: Optional[str] = None,
        provider: Optional[str] = None,
        response_mime_type: Optional[str] = None,
        google_api_base_url: Optional[str] = None,
    ):
        self.provider = (provider or os.getenv("IMAGE_GEN_PROVIDER", "google")).lower()
        self.api_key = api_key or os.getenv("IMAGE_GEN_API_KEY", "")
        self.base_url = base_url or os.getenv("IMAGE_GEN_BASE_URL", "")
        self.google_api_base_url = (google_api_base_url or os.getenv("GOOGLE_GENAI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta")).rstrip("/")
        self.response_mime_type = response_mime_type or os.getenv("IMAGE_GEN_RESPONSE_MIME_TYPE", "text/plain")
        self.model = model or os.getenv("IMAGE_GEN_MODEL")
        self.response_model = os.getenv("IMAGE_GEN_RESPONSE_MODEL")
        self.text_overlay = os.getenv("RENDER_TEXT_OVERLAY", "false").lower() in ("1", "true", "yes")
        self.include_content_in_bg = os.getenv("IMAGE_BG_INCLUDE_CONTENT", "false").lower() in ("1", "true", "yes")
        
        if not self.model:
            if self.provider == "google":
                self.model = "gemini-3.1-flash-image-preview"
            elif self.provider == "openai":
                self.model = "gpt-image-1"
            else:
                self.model = "google/gemini-3-pro-image-preview"
        
        if self.provider == "openrouter":
            if not self.base_url:
                self.base_url = "https://openrouter.ai/api/v1"
            self.client = OpenAI(api_key=self.api_key, base_url=self.base_url)
        elif self.provider == "openai":
            if not self.base_url:
                self.base_url = "https://api.openai.com/v1"
            self.client = OpenAI(api_key=self.api_key, base_url=self.base_url)
            if not self.response_model:
                if self.model and not self._is_openai_image_model(self.model):
                    self.response_model = self.model
                else:
                    self.response_model = "gpt-4.1"
        elif self.provider == "google":
            self.client = None
        else:
            raise ValueError(f"Unsupported image generation provider: {self.provider}")

    @staticmethod
    def _is_openai_image_model(model_name: Optional[str]) -> bool:
        if not model_name:
            return False
        return model_name.startswith("gpt-image-") or model_name in {"dall-e-2", "dall-e-3", "chatgpt-image-latest"}
    
    def generate(
        self,
        plan: ContentPlan,
        gen_input: GenerationInput,
        max_workers: int = 1,
        save_callback = None,
    ) -> List[GeneratedImage]:
        """
        Generate images from ContentPlan.
        
        Args:
            plan: ContentPlan from ContentPlanner
            gen_input: GenerationInput with config and origin
            max_workers: Maximum parallel workers for slides (3rd+ slides run in parallel)
            save_callback: Optional callback function(generated_image, index, total) called after each image
        
        Returns:
            List of GeneratedImage (1 for poster, N for slides)
        """
        figure_images = self._load_figure_images(plan, gen_input.origin.base_path)
        style_name = gen_input.config.style.value
        custom_style = gen_input.config.custom_style
        
        # Process custom style with LLM if needed
        processed_style = None
        if style_name == "custom" and custom_style:
            processed_style = process_custom_style(custom_style, client=self.client)
            if not processed_style.valid:
                raise ValueError(f"Invalid custom style: {processed_style.error}")
        
        all_sections_md = self._format_sections_markdown(plan)
        all_images = self._filter_images(plan.sections, figure_images)
        
        if plan.output_type == "poster":
            result = self._generate_poster(style_name, processed_style, all_sections_md, all_images)
            if save_callback and result:
                save_callback(result[0], 0, 1)
            return result
        else:
            return self._generate_slides(plan, style_name, processed_style, all_sections_md, figure_images, max_workers, save_callback)
    
    def _generate_poster(self, style_name, processed_style: Optional[ProcessedStyle], sections_md, images) -> List[GeneratedImage]:
        """Generate 1 poster image."""
        prompt = self._build_poster_prompt(
            format_prefix=FORMAT_POSTER,
            style_name=style_name,
            processed_style=processed_style,
            sections_md=sections_md,
        )
        ref_images = [] if self.text_overlay else images
        size_override = self._get_size_override("poster")
        aspect_ratio_override = self._get_aspect_ratio_override("poster")
        image_data, mime_type = self._call_model(
            prompt,
            ref_images,
            size_override=size_override,
            aspect_ratio_override=aspect_ratio_override,
        )
        return [GeneratedImage(section_id="poster", image_data=image_data, mime_type=mime_type)]
    
    def _generate_slides(self, plan, style_name, processed_style: Optional[ProcessedStyle], all_sections_md, figure_images, max_workers: int, save_callback=None) -> List[GeneratedImage]:
        """Generate N slide images (slides 1-2 sequential, 3+ parallel)."""
        results = []
        total = len(plan.sections)
        
        # Select layout rules based on style
        if style_name == "custom":
            layouts = SLIDE_LAYOUTS_DEFAULT
        elif style_name == "doraemon":
            layouts = SLIDE_LAYOUTS_DORAEMON
        else:
            layouts = SLIDE_LAYOUTS_ACADEMIC
        
        style_ref_image = None  # Store 2nd slide as reference for all subsequent slides
        
        # Generate first 2 slides sequentially (slide 1: no ref, slide 2: becomes ref)
        for i in range(min(2, total)):
            section = plan.sections[i]
            section_md = self._format_single_section_markdown(section, plan)
            layout_rule = layouts.get(section.section_type, layouts["content"])
            
            prompt = self._build_slide_prompt(
                style_name=style_name,
                processed_style=processed_style,
                sections_md=section_md,
                layout_rule=layout_rule,
                slide_info=f"Slide {i+1} of {total}",
                context_md=all_sections_md,
            )
            
            section_images = self._filter_images([section], figure_images)
            reference_images = []
            if style_ref_image:
                reference_images.append(style_ref_image)
            if not self.text_overlay:
                reference_images.extend(section_images)
            size_override = self._get_size_override("slides")
            aspect_ratio_override = self._get_aspect_ratio_override("slides")
            image_data, mime_type = self._call_model(
                prompt,
                reference_images,
                size_override=size_override,
                aspect_ratio_override=aspect_ratio_override,
            )
            
            # Save 2nd slide (i=1) as style reference
            if i == 1:
                style_ref_image = {
                    "figure_id": "Reference Slide",
                    "caption": "STRICTLY MAINTAIN: same background color, same accent color, same font style, same chart/icon style. Keep visual consistency.",
                    "base64": base64.b64encode(image_data).decode("utf-8"),
                    "mime_type": mime_type,
                }
            
            generated_img = GeneratedImage(section_id=section.id, image_data=image_data, mime_type=mime_type)
            results.append(generated_img)
            
            # Save immediately if callback provided
            if save_callback:
                save_callback(generated_img, i, total)
        
        # Generate remaining slides in parallel (from 3rd onwards)
        if total > 2:
            results_dict = {}
            
            def generate_single(i, section):
                section_md = self._format_single_section_markdown(section, plan)
                layout_rule = layouts.get(section.section_type, layouts["content"])
                
                prompt = self._build_slide_prompt(
                    style_name=style_name,
                    processed_style=processed_style,
                    sections_md=section_md,
                    layout_rule=layout_rule,
                    slide_info=f"Slide {i+1} of {total}",
                    context_md=all_sections_md,
                )
                
                section_images = self._filter_images([section], figure_images)
                reference_images = [style_ref_image] if style_ref_image else []
                if not self.text_overlay:
                    reference_images.extend(section_images)
                size_override = self._get_size_override("slides")
                aspect_ratio_override = self._get_aspect_ratio_override("slides")
                image_data, mime_type = self._call_model(
                    prompt,
                    reference_images,
                    size_override=size_override,
                    aspect_ratio_override=aspect_ratio_override,
                )
                return i, GeneratedImage(section_id=section.id, image_data=image_data, mime_type=mime_type)
            
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(generate_single, i, plan.sections[i]): i
                    for i in range(2, total)
                }
                
                for future in as_completed(futures):
                    idx, generated_img = future.result()
                    results_dict[idx] = generated_img
                    
                    # Save immediately if callback provided
                    if save_callback:
                        save_callback(generated_img, idx, total)
            
            # Append in order
            for i in range(2, total):
                results.append(results_dict[i])
        
        return results
    
    def _format_custom_style_for_poster(self, ps: ProcessedStyle) -> str:
        """Format ProcessedStyle into style hints string for poster."""
        parts = [
            ps.style_name + ".",
            "English text only.",
            "Use ROUNDED sans-serif fonts for ALL text.",
            "Characters should react to or interact with the content, with appropriate poses/actions and sizes - not just decoration."
            f"LIMITED COLOR PALETTE (3-4 colors max): {ps.color_tone}.",
            POSTER_COMMON_STYLE_RULES,
        ]
        if ps.special_elements:
            parts.append(ps.special_elements + ".")
        return " ".join(parts)
    
    def _format_custom_style_for_slide(self, ps: ProcessedStyle) -> str:
        """Format ProcessedStyle into style hints string for slide."""
        parts = [
            ps.style_name + ".",
            "English text only.",
            "Use ROUNDED sans-serif fonts for ALL text.",
            "Characters should react to or interact with the content, with appropriate poses/actions and sizes - not just decoration.",
            f"LIMITED COLOR PALETTE (3-4 colors max): {ps.color_tone}.",
            SLIDE_COMMON_STYLE_RULES,
        ]
        if ps.special_elements:
            parts.append(ps.special_elements + ".")
        return " ".join(parts)
    
    def _build_poster_prompt(self, format_prefix, style_name, processed_style: Optional[ProcessedStyle], sections_md) -> str:
        """Build prompt for poster."""
        parts = [format_prefix]
        if style_name == "custom" and processed_style and not self.text_overlay:
            parts.append(f"Style: {self._format_custom_style_for_poster(processed_style)}")
            if processed_style.decorations:
                parts.append(f"Decorations: {processed_style.decorations}")
        else:
            if self.text_overlay and style_name == "doraemon":
                parts.append(
                    "Playful clean anime-inspired style with rounded shapes and soft gradients. "
                    "No specific characters or trademarks."
                )
            else:
                parts.append(POSTER_STYLE_HINTS.get(style_name, POSTER_STYLE_HINTS["academic"]))
        parts.append(POSTER_SAFE_AREA_HINT)
        
        parts.append(VISUALIZATION_HINTS)
        if not self.text_overlay:
            parts.append(POSTER_FIGURE_HINT)
        if self.text_overlay:
            parts.append(NO_TEXT_HINT)
        if not self.text_overlay or self.include_content_in_bg:
            parts.append(f"---\nContent:\n{sections_md}")
        else:
            parts.append("---\nLayout:\n3-column academic poster with clean modular blocks, empty placeholders for title, sections, charts, and captions.")
        
        return "\n\n".join(parts)
    
    def _build_slide_prompt(self, style_name, processed_style: Optional[ProcessedStyle], sections_md, layout_rule, slide_info, context_md) -> str:
        """Build prompt for slide with layout rules and consistency."""
        parts = [FORMAT_SLIDE]
        if style_name == "custom" and processed_style and not self.text_overlay:
            parts.append(f"Style: {self._format_custom_style_for_slide(processed_style)}")
        else:
            if self.text_overlay and style_name == "doraemon":
                parts.append(
                    "Playful clean anime-inspired style with rounded shapes and soft gradients. "
                    "No specific characters or trademarks."
                )
            else:
                parts.append(SLIDE_STYLE_HINTS.get(style_name, SLIDE_STYLE_HINTS["academic"]))
        
        # Add layout rule, then decorations if custom style
        parts.append(layout_rule)
        if style_name == "custom" and processed_style and processed_style.decorations:
            parts.append(f"Decorations: {processed_style.decorations}")
        
        parts.append(VISUALIZATION_HINTS)
        parts.append(CONSISTENCY_HINT)
        if not self.text_overlay:
            parts.append(SLIDE_FIGURE_HINT)
        if self.text_overlay:
            parts.append(NO_TEXT_HINT)
        
        parts.append(slide_info)
        if not self.text_overlay or self.include_content_in_bg:
            parts.append(f"---\nFull presentation context:\n{context_md}")
            parts.append(f"---\nThis slide content:\n{sections_md}")
        else:
            parts.append("---\nLayout:\nClean 16:9 slide with header bar, body blocks, and chart placeholders. No text.")
        
        return "\n\n".join(parts)
    
    def _format_sections_markdown(self, plan: ContentPlan) -> str:
        """Format all sections as markdown."""
        parts = []
        for section in plan.sections:
            parts.append(self._format_single_section_markdown(section, plan))
        return "\n\n---\n\n".join(parts)
    
    def _format_single_section_markdown(self, section: Section, plan: ContentPlan) -> str:
        """Format a single section as markdown."""
        lines = [f"## {section.title}", "", section.content]
        
        for ref in section.tables:
            table = plan.tables_index.get(ref.table_id)
            if table:
                focus_str = f" (focus: {ref.focus})" if ref.focus else ""
                lines.append("")
                lines.append(f"**{ref.table_id}**{focus_str}:")
                lines.append(ref.extract if ref.extract else table.html_content)
        
        for ref in section.figures:
            fig = plan.figures_index.get(ref.figure_id)
            if fig:
                focus_str = f" (focus: {ref.focus})" if ref.focus else ""
                caption = f": {fig.caption}" if fig.caption else ""
                lines.append("")
                lines.append(f"**{ref.figure_id}**{focus_str}{caption}")
                lines.append("[Image attached]")
        
        return "\n".join(lines)
    
    def _load_figure_images(self, plan: ContentPlan, base_path: str) -> List[dict]:
        """Load figure images as base64."""
        images = []
        mime_map = {
            ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"
        }
        
        for fig_id, fig in plan.figures_index.items():
            if base_path:
                img_path = Path(base_path) / fig.image_path
            else:
                img_path = Path(fig.image_path)
            
            if not img_path.exists():
                continue
            
            mime_type = mime_map.get(img_path.suffix.lower(), "image/jpeg")
            
            try:
                with open(img_path, "rb") as f:
                    img_data = base64.b64encode(f.read()).decode("utf-8")
                images.append({
                    "figure_id": fig_id,
                    "caption": fig.caption,
                    "base64": img_data,
                    "mime_type": mime_type,
                })
            except Exception:
                continue
        
        return images
    
    def _filter_images(self, sections: List[Section], figure_images: List[dict]) -> List[dict]:
        """Filter images used in given sections."""
        used_ids = set()
        for section in sections:
            for ref in section.figures:
                used_ids.add(ref.figure_id)
        return [img for img in figure_images if img.get("figure_id") in used_ids]
    
    def _call_model(
        self,
        prompt: str,
        reference_images: List[dict],
        size_override: Optional[str] = None,
        aspect_ratio_override: Optional[str] = None,
    ) -> tuple:
        """Call image generation provider based on configuration."""
        if self.provider == "google":
            return self._call_model_google(
                prompt,
                reference_images,
                aspect_ratio_override=aspect_ratio_override,
            )
        if self.provider == "openai":
            return self._call_model_openai(prompt, reference_images, size_override=size_override)
        return self._call_model_openrouter(prompt, reference_images)

    def _get_size_override(self, output_type: str) -> Optional[str]:
        if output_type == "slides":
            return os.getenv("SLIDE_IMAGE_SIZE") or os.getenv("IMAGE_GEN_SIZE")
        if output_type == "poster":
            return os.getenv("POSTER_IMAGE_SIZE") or os.getenv("IMAGE_GEN_SIZE")
        return os.getenv("IMAGE_GEN_SIZE")

    def _get_aspect_ratio_override(self, output_type: str) -> Optional[str]:
        if output_type == "slides":
            return os.getenv("SLIDE_IMAGE_ASPECT_RATIO") or os.getenv("IMAGE_GEN_ASPECT_RATIO")
        if output_type == "poster":
            return os.getenv("POSTER_IMAGE_ASPECT_RATIO") or os.getenv("IMAGE_GEN_ASPECT_RATIO")
        return os.getenv("IMAGE_GEN_ASPECT_RATIO")

    def _call_model_openai(self, prompt: str, reference_images: List[dict], size_override: Optional[str] = None) -> tuple:
        """Call OpenAI Responses API image generation tool with optional references."""
        logger = logging.getLogger(__name__)
        request_id = _build_request_id("image-openai")

        tool = {"type": "image_generation"}
        size = size_override or os.getenv("IMAGE_GEN_SIZE")
        quality = os.getenv("IMAGE_GEN_QUALITY")
        background = os.getenv("IMAGE_GEN_BACKGROUND")
        output_format = os.getenv("IMAGE_GEN_FORMAT")
        output_compression = os.getenv("IMAGE_GEN_COMPRESSION")
        action = os.getenv("IMAGE_GEN_ACTION")

        if size:
            tool["size"] = size
        if quality:
            tool["quality"] = quality
        if background:
            tool["background"] = background
        if output_format:
            tool["output_format"] = output_format
        if output_compression:
            tool["output_compression"] = int(output_compression)
        if action:
            tool["action"] = action

        content = [{"type": "input_text", "text": prompt}]
        for img in reference_images:
            if not img.get("base64") or not img.get("mime_type"):
                continue
            content.append({
                "type": "input_image",
                "image_url": f"data:{img['mime_type']};base64,{img['base64']}",
            })

        try:
            response = self.client.responses.create(
                model=self.response_model,
                input=[{"role": "user", "content": content}],
                tools=[tool],
                tool_choice={"type": "image_generation"},
            )

            image_calls = [
                output for output in response.output
                if getattr(output, "type", None) == "image_generation_call"
            ]
            if not image_calls:
                raise RuntimeError("Image generation failed - no image_generation_call in response")

            call = image_calls[0]
            b64 = getattr(call, "result", None)
            if not b64:
                raise RuntimeError("Image generation failed - empty result")

            fmt = getattr(call, "output_format", None) or tool.get("output_format")
            if fmt:
                fmt = fmt.lower()
                if fmt in ("jpg", "jpeg"):
                    mime_type = "image/jpeg"
                elif fmt == "webp":
                    mime_type = "image/webp"
                else:
                    mime_type = "image/png"
            else:
                mime_type = self.response_mime_type if self.response_mime_type.startswith("image/") else "image/png"

            _get_usage_tracker().track_openai_response(
                response=response,
                operation="image_generation",
                request_id=request_id,
                model=getattr(response, "model", None) or self.response_model,
                route="paper2slides.generator.image_generator._call_model_openai",
                meta={
                    "image_model": self.model,
                    "reference_image_count": len(reference_images),
                    "size": size,
                    "quality": quality,
                    "background": background,
                    "output_format": tool.get("output_format"),
                },
            )
            return base64.b64decode(b64), mime_type
        except Exception as e:
            logger.error(f"OpenAI image generation error: {str(e)}")
            raise
    
    def _call_model_openrouter(self, prompt: str, reference_images: List[dict]) -> tuple:
        """Call the image generation model with retry logic."""
        logger = logging.getLogger(__name__)
        content = [{"type": "text", "text": prompt}]
        
        # Add each image with figure_id and caption label
        for img in reference_images:
            if img.get("base64") and img.get("mime_type"):
                fig_id = img.get("figure_id", "Figure")
                caption = img.get("caption", "")
                label = f"[{fig_id}]: {caption}" if caption else f"[{fig_id}]"
                content.append({"type": "text", "text": label})
                content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:{img['mime_type']};base64,{img['base64']}"}
                })
        
        # Retry logic for API calls
        max_retries = 3
        retry_delay = 2  # seconds
        
        for attempt in range(max_retries):
            try:
                logger.info(f"Calling image generation API (attempt {attempt + 1}/{max_retries})...")
                
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "user", "content": content}],
                    extra_body={"modalities": ["image", "text"]}
                )
                
                # Check if response is valid
                if response is None:
                    error_msg = "API returned None response - possible rate limit or API error"
                    logger.warning(f"{error_msg} (attempt {attempt + 1}/{max_retries})")
                    if attempt < max_retries - 1:
                        time.sleep(retry_delay * (attempt + 1))
                        continue
                    raise RuntimeError(error_msg)
                
                if not hasattr(response, 'choices') or not response.choices:
                    error_msg = f"API response has no choices: {response}"
                    logger.warning(f"{error_msg} (attempt {attempt + 1}/{max_retries})")
                    if attempt < max_retries - 1:
                        time.sleep(retry_delay * (attempt + 1))
                        continue
                    raise RuntimeError(error_msg)
                
                message = response.choices[0].message
                if hasattr(message, 'images') and message.images:
                    image_url = message.images[0]['image_url']['url']
                    if image_url.startswith('data:'):
                        header, base64_data = image_url.split(',', 1)
                        mime_type = header.split(':')[1].split(';')[0]
                        logger.info("Image generation successful")
                        return base64.b64decode(base64_data), mime_type
                
                error_msg = "Image generation failed - no images in response"
                logger.warning(f"{error_msg} (attempt {attempt + 1}/{max_retries})")
                if attempt < max_retries - 1:
                    time.sleep(retry_delay * (attempt + 1))
                    continue
                raise RuntimeError(error_msg)
                
            except Exception as e:
                logger.error(f"Error in API call (attempt {attempt + 1}/{max_retries}): {str(e)}")
                if attempt < max_retries - 1:
                    time.sleep(retry_delay * (attempt + 1))
                    continue
                raise
        
        raise RuntimeError("Image generation failed after all retry attempts")
    
    def _call_model_google(
        self,
        prompt: str,
        reference_images: List[dict],
        aspect_ratio_override: Optional[str] = None,
    ) -> tuple:
        """Call the official Google Gemini API for image generation."""
        logger = logging.getLogger(__name__)
        request_id = _build_request_id("image-google")
        max_retries = 3
        retry_delay = 2  # seconds
        
        model_name = self.model if self.model.startswith("models/") else f"models/{self.model}"
        url = f"{self.google_api_base_url}/{model_name}:generateContent"
        
        model_key = model_name.split("/", 1)[-1]
        image_capable_prefixes = (
            "gemini-2.5-flash-image",
            "gemini-3.1-flash-image-preview",
            "gemini-3-pro-image-preview",
        )
        if not model_key.startswith(image_capable_prefixes):
            raise ValueError(
                f"Model '{model_name}' does not support image responses with the Google Gemini API. "
                "Use an image-capable model such as 'models/gemini-2.5-flash-image' "
                "or 'models/gemini-3.1-flash-image-preview'."
            )
        
        # Compose prompt parts with optional inline reference images
        parts = [{"text": prompt}]
        for img in reference_images:
            if img.get("base64") and img.get("mime_type"):
                fig_id = img.get("figure_id", "Figure")
                caption = img.get("caption", "")
                label = f"[{fig_id}]: {caption}" if caption else f"[{fig_id}]"
                parts.append({"text": label})
                parts.append({
                    "inlineData": {
                        "mimeType": img["mime_type"],
                        "data": img["base64"],
                    }
                })
        
        generation_config = {}
        aspect_ratio = aspect_ratio_override or os.getenv("IMAGE_GEN_ASPECT_RATIO")
        if aspect_ratio:
            generation_config["imageConfig"] = {"aspectRatio": aspect_ratio}

        payload = {"contents": [{"role": "user", "parts": parts}]}
        if generation_config:
            payload["generationConfig"] = generation_config
        
        for attempt in range(max_retries):
            try:
                logger.info(f"Calling Google Gemini image API (attempt {attempt + 1}/{max_retries})...")
                response = requests.post(
                    url,
                    params={"key": self.api_key},
                    json=payload,
                    timeout=60,
                )
                
                if response.status_code >= 400:
                    logger.warning(f"Google API error {response.status_code}: {response.text[:200]}")
                    if attempt < max_retries - 1:
                        time.sleep(retry_delay * (attempt + 1))
                        continue
                    response.raise_for_status()
                
                data = response.json()
                candidates = data.get("candidates", [])
                if not candidates:
                    error_msg = "Google API response has no candidates"
                    logger.warning(f"{error_msg} (attempt {attempt + 1}/{max_retries})")
                    if attempt < max_retries - 1:
                        time.sleep(retry_delay * (attempt + 1))
                        continue
                    raise RuntimeError(error_msg)
                
                parts = candidates[0].get("content", {}).get("parts", [])
                for part in parts:
                    inline = part.get("inlineData")
                    if inline and inline.get("data"):
                        mime_type = inline.get("mimeType") or self.response_mime_type
                        logger.info("Image generation successful (Google Gemini)")
                        _get_usage_tracker().track_gemini_response(
                            raw_response=data,
                            operation="image_generation",
                            request_id=request_id,
                            model=model_key,
                            route="paper2slides.generator.image_generator._call_model_google",
                            meta={
                                "reference_image_count": len(reference_images),
                                "aspect_ratio": aspect_ratio,
                            },
                        )
                        return base64.b64decode(inline["data"]), mime_type
                    
                    text_data = part.get("text")
                    if text_data:
                        try:
                            decoded = base64.b64decode(text_data, validate=True)
                            logger.info("Image generation successful (Google Gemini, text base64 payload)")
                            fallback_mime_type = (
                                self.response_mime_type
                                if self.response_mime_type.startswith("image/")
                                else "image/png"
                            )
                            _get_usage_tracker().track_gemini_response(
                                raw_response=data,
                                operation="image_generation",
                                request_id=request_id,
                                model=model_key,
                                route="paper2slides.generator.image_generator._call_model_google",
                                meta={
                                    "reference_image_count": len(reference_images),
                                    "aspect_ratio": aspect_ratio,
                                },
                            )
                            return decoded, fallback_mime_type
                        except Exception:
                            continue
                
                error_msg = "Image generation failed - no image payload in response"
                logger.warning(f"{error_msg} (attempt {attempt + 1}/{max_retries})")
                if attempt < max_retries - 1:
                    time.sleep(retry_delay * (attempt + 1))
                    continue
                raise RuntimeError(error_msg)
            
            except Exception as e:
                logger.error(f"Error in Google API call (attempt {attempt + 1}/{max_retries}): {str(e)}")
                if attempt < max_retries - 1:
                    time.sleep(retry_delay * (attempt + 1))
                    continue
                raise
        
        raise RuntimeError("Image generation failed after all retry attempts")


def save_images_as_pdf(images: List[GeneratedImage], output_path: str):
    """
    Save generated images as a single PDF file.
    
    Args:
        images: List of GeneratedImage from ImageGenerator.generate()
        output_path: Output PDF file path
    """
    from PIL import Image
    import io
    
    pdf_images = []
    
    for img in images:
        # Load image from bytes
        pil_img = Image.open(io.BytesIO(img.image_data))
        
        # Convert RGBA to RGB (PDF doesn't support alpha)
        if pil_img.mode == 'RGBA':
            pil_img = pil_img.convert('RGB')
        elif pil_img.mode != 'RGB':
            pil_img = pil_img.convert('RGB')
        
        pdf_images.append(pil_img)
    
    if pdf_images:
        # Save first image and append the rest
        pdf_images[0].save(
            output_path,
            save_all=True,
            append_images=pdf_images[1:] if len(pdf_images) > 1 else [],
            resolution=100.0,
        )
        print(f"PDF saved: {output_path}")
