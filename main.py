# D:\AxiomGraphPro\axiom-backend\main.py
import io
import re
import gc
import zipfile
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Dict

app = FastAPI(title="AxiomGraph Pro Turbo Engine")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

VALID_EXTENSIONS = ('.js', '.jsx', '.ts', '.tsx', '.py', '.java', '.cpp', '.c', '.dart')
# Block listing heavy build cache formats immediately to save CPU cycles
IGNORE_KEYWORDS = [
    '/.gradle/', '/.idea/', '/build/', '/node_modules/', '/.git/', 
    'gradlew', 'settings.gradle', '.png', '.jpg', '.jpeg', '.svg', '.mp4', '.pdf'
]

GLOBAL_CODE_VAULT = {}

def extract_dependencies(file_content: str, extension: str) -> List[str]:
    dependencies = []
    try:
        if extension == '.java':
            # Fast scan limited to structural import blocks
            for match in re.finditer(r'import\s+[a-zA-Z0-9_\.]+\.([a-zA-Z0-9_]+)\s*;', file_content):
                dependencies.append(match.group(1))
        elif extension in ('.js', '.jsx', '.ts', '.tsx'):
            for match in re.finditer(r"from\s+['\"]([^'\"]+)['\"]|require\s*\(\s*['\"]([^'\"]+)['\"]", file_content):
                dep = match.group(1) or match.group(2)
                if dep: dependencies.append(dep.split('/')[-1])
        elif extension == '.py':
            for match in re.finditer(r'^import\s+([a-zA-Z0-9_]+)|^from\s+([a-zA-Z0-9_]+)\s+import', file_content, re.MULTILINE):
                dependencies.append(match.group(1) or match.group(2))
    except Exception:
        pass
    return list(set(dependencies))

def profile_code_metrics(file_content: str, extension: str) -> Dict:
    # Read baseline line slices faster
    lines_count = file_content.count('\n') + 1
    function_count = 0
    
    try:
        if extension in ('.java', '.js', '.jsx', '.ts', '.tsx', '.dart'):
            function_count = len(re.findall(r'(public|private|protected|static|\s)\s+[a-zA-Z0-9_<>]+\s+[a-zA-Z0-9_]+\s*\(|function\s+[a-zA-Z0-9_]+\s*\(', file_content))
        elif extension == '.py':
            function_count = len(re.findall(r'^\s*def\s+[a-zA-Z0-9_]+\s*\(', file_content, re.MULTILINE))
    except Exception:
        pass
        
    if function_count == 0:
        function_count = max(1, lines_count // 30)

    try:
        branch_points = len(re.findall(r'\b(if|for|while|switch|case|catch)\b', file_content))
        complexity_index = min(100, int(((branch_points * 3) / max(1, lines_count // 10)) * 10) + 10)
    except Exception:
        complexity_index = 12
    
    rating = "Easy" if complexity_index < 30 else "Medium" if complexity_index < 65 else "Hard"
    return {"functionsCount": function_count, "complexityIndex": complexity_index, "complexityRating": rating}

@app.post("/api/ingest")
async def ingest_repository(file: UploadFile = File(...)):
    if not file.filename.endswith('.zip'):
        raise HTTPException(status_code=400, detail="Only compressed .zip archives are supported.")
    
    try:
        # Stream bytes instantly without memory leak caching
        file_bytes = await file.read()
        zip_buffer = io.BytesIO(file_bytes)
        
        nodes = []
        links = []
        GLOBAL_CODE_VAULT.clear()

        with zipfile.ZipFile(zip_buffer, 'r') as zip_ref:
            # High speed iteration mapping
            for file_info in zip_ref.infolist():
                if file_info.is_dir():
                    continue
                
                filename = file_info.filename
                filename_lower = filename.lower()
                
                # Fast exclusion drop rules
                if any(keyword in filename_lower for keyword in IGNORE_KEYWORDS):
                    continue
                if not filename_lower.endswith(VALID_EXTENSIONS):
                    continue
                
                # Protect CPU loop from analyzing huge external compiled files
                if file_info.file_size > 1024 * 300: # Skip metrics for files > 300KB for maximum fluid upload
                    continue
                    
                short_name = filename.split('/')[-1]
                size_kb = round(file_info.file_size / 1024, 2)
                cluster = filename.split('/')[-2] if '/' in filename and len(filename.split('/')) > 1 else "Root"
                
                with zip_ref.open(file_info) as f:
                    try:
                        content = f.read().decode('utf-8', errors='ignore')
                    except Exception:
                        continue
                
                if not content.strip():
                    continue

                extracted_deps = extract_dependencies(content, '.' + filename.split('.')[-1])
                metrics = profile_code_metrics(content, '.' + filename.split('.')[-1])
                
                nodes.append({
                    "id": short_name,
                    "path": filename,
                    "size": size_kb,
                    "cluster": cluster,
                    "dependencies": extracted_deps,
                    "rawCode": content,
                    "functionsCount": metrics["functionsCount"],
                    "complexityIndex": metrics["complexityIndex"],
                    "complexityRating": metrics["complexityRating"],
                    "inboundCount": 0,
                    "outboundCount": len(extracted_deps)
                })
                GLOBAL_CODE_VAULT[short_name.lower()] = short_name

            # Fast mapping linkage hashes
            all_node_ids = {node["id"] for node in nodes}
            for node in nodes:
                for dep in node["dependencies"]:
                    target_id = dep if dep in all_node_ids else (f"{dep}.java" if f"{dep}.java" in all_node_ids else (f"{dep}.js" if f"{dep}.js" in all_node_ids else None))
                    if target_id and target_id != node["id"]:
                        links.append({"source": node["id"], "target": target_id})
            
            for node in nodes:
                node["inboundCount"] = sum(1 for link in links if link["target"] == node["id"])

        # Force garbage collection loops to free memory resources instantly
        del file_bytes
        del zip_buffer
        gc.collect()

        return {"nodes": nodes, "links": links}
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Ingestion failed: {str(e)}")

class QueryModel(BaseModel):
    prompt: str

@app.post("/api/query")
async def query_codebase(data: QueryModel):
    search_term = data.prompt.lower()
    for key, original_name in GLOBAL_CODE_VAULT.items():
        if search_term in key or key in search_term:
            return {"target_node": original_name}
    return {"target_node": None}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)