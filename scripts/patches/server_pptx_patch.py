import re

with open('api/server.py', 'r') as f:
    content = f.read()

# 1. Import generate_editable_ppt
import_stmt = "from paper2slides.generator.ppt_master.wrapper import generate_editable_ppt\n"
if "generate_editable_ppt" not in content[:content.find("def export_pptx")]:
    content = content.replace(
        "from paper2slides.utils.path_utils import get_project_name",
        "from paper2slides.utils.path_utils import get_project_name\n" + import_stmt
    )

# 2. Fix slides extraction
content = content.replace(
    'slides = plan.get("sections", [])',
    'slides = plan.get("slides") or plan.get("sections", [])'
)

# 3. Fix rel_path calculation
content = content.replace(
    'rel_path = str(Path(pptx_path).relative_to(OUTPUT_DIR))',
    'rel_path = str(Path(pptx_path).resolve().relative_to(OUTPUT_DIR.resolve()))'
)
content = content.replace(
    'rel_path = str(Path(pptx_path).relative_to(OUTPUT_DIR / session_id))',
    'rel_path = str(Path(pptx_path).resolve().relative_to(OUTPUT_DIR.resolve()))'
)

with open('api/server.py', 'w') as f:
    f.write(content)
