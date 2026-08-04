import re

with open("main.py", "r") as f:
    lines = f.readlines()

new_lines = []
in_func = False
for i, line in enumerate(lines):
    if line.startswith("    async def _run_analysis"):
        in_func = True
        new_lines.append(line)
        continue
    
    if in_func:
        if line.startswith("    # Wrap the logic"):
            in_func = False
            new_lines.append(line)
            continue
        
        if line.startswith("        # Step 1"):
            new_lines.append(line)
            continue
            
        if line.startswith("        try:"):
            new_lines.append(line)
            continue
            
        if line.strip() == "":
            new_lines.append(line)
            continue
            
        if not line.startswith("            "):
            # It starts with 8 spaces, so add 4 more spaces
            new_lines.append("    " + line)
        else:
            new_lines.append(line)
    else:
        new_lines.append(line)

with open("main.py", "w") as f:
    f.writelines(new_lines)
