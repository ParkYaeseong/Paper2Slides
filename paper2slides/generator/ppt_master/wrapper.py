import json
import os
import re
import shutil
import subprocess
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional

from openai import OpenAI

logger = logging.getLogger(__name__)

# Calculate project root and standard directories
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
OUTPUT_DIR = PROJECT_ROOT / "outputs"
PPT_MASTER_DIR = PROJECT_ROOT / "paper2slides" / "utils" / "ppt_master"

# Standard LLM configuration
PROVIDER = os.getenv("IMAGE_GEN_PROVIDER", "google").lower()
# Fallback to RAG_LLM_API_KEY if IMAGE_GEN_API_KEY is missing
API_KEY = os.getenv("IMAGE_GEN_API_KEY") or os.getenv("RAG_LLM_API_KEY", "")
BASE_URL = os.getenv("IMAGE_GEN_BASE_URL", "")
# Prefer LLM_MODEL for text/SVG generation tasks
MODEL = os.getenv("LLM_MODEL") or os.getenv("IMAGE_GEN_MODEL", "gemini-1.5-pro")


def _get_openai_client() -> OpenAI:
    """Initialize OpenAI client pointing to the configured provider."""
    base_url = BASE_URL
    
    # Provider-specific tweaks
    if PROVIDER == "google" and not base_url:
        base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
    elif PROVIDER == "openai" and not base_url:
        base_url = "https://api.openai.com/v1"
        
    return OpenAI(api_key=API_KEY, base_url=base_url)


def _generate_svg_for_slide(client: OpenAI, slide_idx: int, slide_data: dict) -> str:
    """Call LLM to generate an SVG for a single slide based on ppt-master standards."""
    
    system_prompt = """You are an expert presentation designer generating standard SVG markup for PPT Master.
Your task is to output ONLY raw valid SVG code. No markdown formatting, no explanations.

CRITICAL RULES:
1. Use viewBox="0 0 1280 720" (16:9 aspect ratio)
2. Follow SVG constraints exactly:
   - NO <style> or CSS classes (use inline attributes like fill="#000000")
   - NO <mask>, <symbol>, or <foreignObject>
   - NO animations (<animate>) or scripts
3. Use simple elements: <rect>, <circle>, <path>, <text>, <line>, <image>
4. For text, use proper positioning (x, y) and font-size.
5. Create visually appealing, clean business slides.

Available variables you can use:
- Primary Color: #2563EB (Blue)
- Secondary Color: #1E293B (Slate)
- Accent Color: #F59E0B (Amber)
- Background: #FFFFFF (White) or very light gray #F8FAFC
"""

    slide_content_json = json.dumps(slide_data, indent=2, ensure_ascii=False)
    
    user_prompt = f"""Generate a complete SVG for slide #{slide_idx}.
Content payload:
{slide_content_json}

Ensure the output starts with <svg viewBox="0 0 1280 720" xmlns="http://www.w3.org/2000/svg"> and ends with </svg>."""

    print(f"Generating SVG for slide {slide_idx} using {MODEL}...")
    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0.2,
        )
        content = response.choices[0].message.content.strip()
    except Exception as e:
        logger.error(f"LLM call failed for slide {slide_idx}: {e}")
        return ""

    # Robust SVG extraction using regex
    match = re.search(r'(<svg.*?</svg>)', content, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    
    # Fallback to previous cleaning logic
    if content.startswith("```svg"):
        content = content[6:]
    elif content.startswith("```"):
        content = content[3:]
    if content.endswith("```"):
        content = content[:-3]
        
    return content.strip()


def generate_editable_ppt(session_id: str, slide_data_list: List[Dict[str, Any]]) -> Optional[str]:
    """
    Generate an editable PPTX file from JSON slide data using ppt-master.
    """
    print(f"Starting PPTX generation for session {session_id} ({len(slide_data_list)} slides)")
    
    # 1. Setup absolute paths
    project_path = OUTPUT_DIR / session_id / "ppt_project"
    svg_output_dir = project_path / "svg_output"
    exports_dir = project_path / "exports"
    
    if project_path.exists():
        shutil.rmtree(project_path)
        
    svg_output_dir.mkdir(parents=True, exist_ok=True)
    
    # 2. Initialize LLM client
    client = _get_openai_client()
    
    # 3. Generate SVG for each slide
    generated_count = 0
    for i, slide_data in enumerate(slide_data_list, start=1):
        svg_content = _generate_svg_for_slide(client, i, slide_data)
        if not svg_content:
            print(f"Warning: Failed to generate SVG for slide {i}")
            continue
            
        svg_file = svg_output_dir / f"{i:02d}.svg"
        with open(svg_file, "w", encoding="utf-8") as f:
            f.write(svg_content)
        generated_count += 1
            
    if generated_count == 0:
        print("Error: No SVG files were generated")
        return None
        
    print(f"Generated {generated_count} SVG files in {svg_output_dir}")
    
    # 4. Run ppt-master post-processing
    print("Running finalize_svg.py...")
    finalize_script = PPT_MASTER_DIR / "finalize_svg.py"
    
    try:
        res = subprocess.run(
            ["python3", str(finalize_script), str(project_path)],
            check=True,
            capture_output=True,
            text=True
        )
        if res.stdout:
            print(res.stdout)
    except subprocess.CalledProcessError as e:
        print(f"finalize_svg finished with warnings/errors (exit code {e.returncode})")
        if e.stdout: print(f"STDOUT: {e.stdout}")
        if e.stderr: print(f"STDERR: {e.stderr}")
        print("Continuing anyway; some SVGs may not be fully finalized.")
        # Do not return None here
        
    # 5. Run svg -> pptx converter
    print("Running svg_to_pptx.py...")
    svg_to_pptx_script = PPT_MASTER_DIR / "svg_to_pptx.py"
    
    try:
        res = subprocess.run(
            ["python3", str(svg_to_pptx_script), str(project_path), "-s", "final"],
            check=True,
            capture_output=True,
            text=True
        )
        if res.stdout:
            print(res.stdout)
    except subprocess.CalledProcessError as e:
        print(f"svg_to_pptx finished with warnings/errors (exit code {e.returncode})")
        if e.stdout: print(f"STDOUT: {e.stdout}")
        if e.stderr: print(f"STDERR: {e.stderr}")
        print("Continuing to check if a partial PPTX was generated...")
        # Do not return None here; proceed to check if the file was created.
        
    # 6. Find and return the generated PPTX file
    if not exports_dir.exists():
        print(f"Exports directory {exports_dir} was not created")
        return None
        
    pptx_files = sorted(list(exports_dir.glob("*.pptx")), key=os.path.getmtime, reverse=True)
    editable_pptx_files = [f for f in pptx_files if not f.name.endswith("_svg.pptx")]
    
    if editable_pptx_files:
        result_path = str(editable_pptx_files[0])
        print(f"Successfully generated PPTX: {result_path}")
        return result_path
    elif pptx_files:
        result_path = str(pptx_files[0])
        print(f"Warning: Only found SVG snapshot PPTX: {result_path}")
        return result_path
    else:
        print("No PPTX files were generated in the exports directory")
        return None

if __name__ == "__main__":
    # Test stub
    pass
