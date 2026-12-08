"""Build the standalone Colab notebook from the files in this folder."""

import base64
import hashlib
import json
from pathlib import Path
import textwrap

HERE = Path(__file__).resolve().parent
cells = []


def markdown(source):
    cells.append({"cell_type": "markdown", "metadata": {}, "source": textwrap.dedent(source).strip() + "\n"})


def code(source, **metadata):
    cells.append({"cell_type": "code", "metadata": metadata, "execution_count": None,
                  "outputs": [], "source": textwrap.dedent(source).strip() + "\n"})


markdown('''
    # Reqcheck: larger Ollama Decision models on Google Colab

    **Updated notebook:** the six-level criteria, supplied review policy, embedded helper,
    score validation, and Excel report labels are already included. Upload this entire notebook
    to Colab; no manual embedded-file replacement is needed.

    Select **Runtime → Change runtime type → Python 3 → GPU**, then run the cells in order.
    This notebook contains the supplied requirements Excel file, `rules.xlsx`, and the review code.
    No repository clone, TypeSafe API key, or connection to your PC is needed.

    **Input:** `WORD_M3-MLE-NTA-DCS-RPT-000027-Design Basis Report GW3-Preview-Room.xlsx`.
    All weighted rules are taken from the bundled `rules.xlsx`. The originals are never edited.
    These workbooks are embedded in this notebook: sharing it also shares the workbook contents.
    Processing runs on Google's runtime. Results/checkpoints survive runtime deletion only if saved
    to Drive or downloaded.

    This uses real **Decision** models and `/v1/systemone`, with the supplied six severity levels,
    zero-based native score + 1 (a 1–6 output), and a weighted average. A larger model can still
    make mistakes: inspect scores against examples you have reviewed yourself.

    The supplied policy is preserved verbatim, including its instruction to score 10 for N/A.
    The six-level API rubric only returns native scores 0–5 (reported as 1–6). Typed score answers
    do not include quoted violations, severity counts, or an N/A flag; full compliance and N/A
    share the highest criterion. This notebook does not invent those extra outputs.

    GPU allocation and runtime duration are not guaranteed, including on paid plans. See
    [Colab FAQ](https://research.google.com/colaboratory/faq.html) and the companion README.
    The Ollama server stays inside this notebook on `127.0.0.1`; no public tunnel is created.
''')
markdown('''
    ## 1. Configuration
    `auto` chooses from the **currently free** GPU memory: Nimble 9B Q8 at ≥14 GiB,
    Clef 27B Q4 at ≥30 GiB, Clef 27B Q8 at ≥46 GiB. These are conservative fit estimates,
    not speed or accuracy guarantees. A common 16 GB T4 normally selects 9B Q8.
    Choose an explicit tag if you prefer; the notebook does not silently lower its precision.
    Both model families are published under Apache 2.0. Avoid MLX and `:cloud` tags here.

    Keep batch size 4 initially. This avoids putting 48 repeated criteria arrays into one request.
    System One requires criteria per question; they cannot be replaced by shared references.
''')
code('''
    # @title Review settings
    SOURCE_MODEL = "auto" # @param ["auto", "nimble:9b-q8_0", "kev:9b-q8_0", "clef:27b-q4_K_M", "clef:27b-q8_0"]
    NUM_CTX = 8192 # @param {type:"integer"}
    BATCH_SIZE = 4 # @param {type:"integer"}
    TIMEOUT_SECONDS = 900 # @param {type:"integer"}
    USE_DRIVE = False # @param {type:"boolean"}
    DRIVE_ROOT = "/content/drive/MyDrive/Reqcheck" # @param {type:"string"}
    OUTPUT_NAME = "full_review_six_levels" # @param {type:"string"}
    MAX_REQUIREMENTS = 0 # @param {type:"integer"}
    RETRY_FAILED = False # @param {type:"boolean"}
    smoke_signature = None
    # Leave these empty to use the bundled files, or supply paths already in the runtime.
    REQUIREMENTS_PATH = ""
    RULES_PATH = ""
    SHEET_NAME = None        # None selects the suggested requirements sheet.
    TEXT_COLUMN = None       # None detects the text column; otherwise an Excel letter, e.g. "B".
    ID_COLUMN = "auto"       # "auto" detects; None disables; or an Excel letter.
    TYPE_COLUMN = "auto"     # "auto" detects; None disables filtering; or an Excel letter.
''')
markdown('''
    ## 2. Install Python packages and check the GPU
    This installs only notebook dependencies. Ollama and model downloads happen in later cells.
''')
code('''
    import sys, subprocess, json, time, os, re, shutil, hashlib, uuid
    from pathlib import Path
    subprocess.run([sys.executable, "-m", "pip", "install", "-q",
                    "httpx>=0.28,<1", "openpyxl>=3.1.5,<4", "defusedxml>=0.7,<1",
                    "pandas>=2,<4"], check=True)
    import httpx
    import pandas as pd
    from IPython.display import display, JSON

    ROOT = Path("/content/reqcheck_collab")
    ROOT.mkdir(parents=True, exist_ok=True)
    if not shutil.which("nvidia-smi"):
        raise RuntimeError("No NVIDIA GPU. Choose a GPU in Runtime → Change runtime type, reconnect, and rerun.")
    # Free only this notebook's previously loaded aliases before checking available VRAM.
    # This makes reconnect/setup reruns work without counting unrelated GPU allocations.
    if shutil.which("ollama"):
        try:
            prior_ps = httpx.get("http://127.0.0.1:11434/api/ps", timeout=5)
            prior_ps.raise_for_status()
            for item in prior_ps.json().get("models", []):
                if item.get("name", "").startswith("reqcheck-colab-"):
                    subprocess.run(["ollama", "stop", item["name"]], check=True)
        except httpx.RequestError:
            pass  # A server has not been started in a fresh runtime.
    gpu_rows = subprocess.check_output([
        "nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"
    ], text=True).strip().splitlines()
    gpu_name, total_mib, free_mib = [part.strip() for part in gpu_rows[0].split(",")]
    free_gib = int(free_mib) / 1024
    print(f"GPU 0: {gpu_name}; total {int(total_mib)/1024:.1f} GiB; free {free_gib:.1f} GiB")
    print(f"Runtime disk free: {shutil.disk_usage(ROOT).free / 2**30:.1f} GiB")
    MODEL_LIMITS = {
        "nimble:9b-q8_0": (14, 9.5), "kev:9b-q8_0": (14, 9.5),
        "clef:27b-q4_K_M": (30, 20), "clef:27b-q8_0": (46, 30),
    }
    if SOURCE_MODEL == "auto":
        source_model = ("clef:27b-q8_0" if free_gib >= 46 else
                        "clef:27b-q4_K_M" if free_gib >= 30 else "nimble:9b-q8_0")
    else:
        source_model = SOURCE_MODEL
    if source_model not in MODEL_LIMITS:
        raise ValueError("Choose one of the verified local GGUF tags in the configuration.")
    minimum_gib, download_gb = MODEL_LIMITS[source_model]
    if free_gib < minimum_gib:
        raise RuntimeError(f"{source_model} needs approximately {minimum_gib}+ GiB free VRAM for this setup. "
                           "Choose a larger GPU runtime or free GPU memory; no smaller model was substituted.")
    if not 2048 <= NUM_CTX <= 32768 or not 1 <= BATCH_SIZE <= 64 or TIMEOUT_SECONDS < 1:
        raise ValueError("Use NUM_CTX 2048..32768, BATCH_SIZE 1..64, and a positive timeout.")
    if MAX_REQUIREMENTS < 0 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}", OUTPUT_NAME):
        raise ValueError("Use MAX_REQUIREMENTS >= 0 and a simple OUTPUT_NAME containing letters, digits, _ or -.")
    print("Selected source model:", source_model, f"(about {download_gb} GB download)")
''')
markdown('''
    ## 3. Optional persistent output storage
    With `USE_DRIVE=True`, Google will ask you to mount your own Drive. Otherwise outputs remain
    in `/content/reqcheck_collab/outputs`. Models stay on runtime disk, not Drive, for faster loading.
''')
code('''
    if USE_DRIVE:
        from google.colab import drive
        drive.mount("/content/drive")
        storage = Path(DRIVE_ROOT)
    else:
        storage = ROOT
    OUTPUT_ROOT = storage / "outputs"
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    output_dir = OUTPUT_ROOT / OUTPUT_NAME
    print("Full-review outputs:", output_dir)
''')
markdown('''
    ## 4. Restore the provided Excel files and review code
    The next cell carries the embedded files. It verifies SHA-256 hashes before restoring them
    into this runtime. You do not have to upload the Excel files separately.
''')

paths = [HERE / "reqcheck_colab.py", *sorted((HERE / "notebook_support").glob("*.py")),
         *sorted((HERE / "data").glob("*.xlsx"))]
embedded = {}
manifest = {}
for path in paths:
    content = path.read_bytes()
    key = path.relative_to(HERE).as_posix()
    embedded[key] = base64.b64encode(content).decode("ascii")
    manifest[key] = {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}
payload_source = "# @title Restore bundled files (workbook contents are embedded here)\nimport base64\n"
assignments = "EMBEDDED_FILES = " + json.dumps(embedded, indent=4) + "\n"
assignments += "EMBEDDED_MANIFEST = " + json.dumps(manifest, indent=4) + "\n"
payload_source += assignments
payload_source += textwrap.dedent('''
    for relative, encoded in EMBEDDED_FILES.items():
        content = base64.b64decode(encoded, validate=True)
        if hashlib.sha256(content).hexdigest() != EMBEDDED_MANIFEST[relative]["sha256"]:
            raise ValueError(f"Bundled file failed integrity validation: {relative}")
        target = ROOT / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import importlib
    importlib.invalidate_caches()
    import notebook_support.workbooks as _workbooks
    import notebook_support.reports as _reports
    importlib.reload(_workbooks)
    importlib.reload(_reports)
    import reqcheck_colab as engine
    engine = importlib.reload(engine)
    smoke_signature = None
    print(f"Loaded {len(engine.CRITERIA)} scoring levels. Rerun preview and smoke test; use a new OUTPUT_NAME for this rubric.")
    requirements_file = Path(REQUIREMENTS_PATH) if REQUIREMENTS_PATH else ROOT / "data" / "WORD_M3-MLE-NTA-DCS-RPT-000027-Design Basis Report GW3-Preview-Room.xlsx"
    rules_file = Path(RULES_PATH) if RULES_PATH else ROOT / "data" / "rules.xlsx"
    print("Requirements:", requirements_file.name)
    print("Rules:", rules_file.name)
''')
code(payload_source, cellView="form")
(HERE / "EMBEDDED_FILES.py").write_text(payload_source, encoding="utf-8")
(HERE / "embedded_files_assignments.py").write_text(
    "# Replace BOTH assignments together to keep the integrity hashes consistent.\n" + assignments, encoding="utf-8")
markdown('''
    ## 5. Optional: upload replacement files
    Skip unchanged. To replace an input, set its flag below and choose exactly one `.xlsx` file.
    Replacement rules must contain `Rule ID`, `Description`, `Weight`.
''')
code('''
    REPLACE_REQUIREMENTS = False # @param {type:"boolean"}
    REPLACE_RULES = False # @param {type:"boolean"}
    if REPLACE_REQUIREMENTS or REPLACE_RULES:
        from google.colab import files
        def upload_xlsx(label):
            print(label)
            uploaded = files.upload()
            if len(uploaded) != 1:
                raise ValueError("Upload exactly one .xlsx file for this input.")
            name, content = next(iter(uploaded.items()))
            if not name.lower().endswith(".xlsx"):
                raise ValueError("Only .xlsx workbooks are supported.")
            target = ROOT / "uploaded" / label / Path(name).name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            return target
        if REPLACE_REQUIREMENTS:
            requirements_file = upload_xlsx("requirements")
        if REPLACE_RULES:
            rules_file = upload_xlsx("rules")
''')
markdown('''
    ## 6. Preview and confirm the workbook mapping
    Detection uses the same workbook reader as the app. Only nonblank statements are reviewed;
    a detected Type column restricts rows to Requirement / Requirements / Req. Set `TYPE_COLUMN=None`
    if that filtering is unwanted. Duplicate IDs remain distinct by worksheet and Excel row.
    The app's input bounds still apply: up to 500 requirements, 100 rules, and 10 MB per workbook.
''')
code('''
    workbook_info = engine.inspect_workbook(requirements_file)
    display(pd.DataFrame([{
        "sheet": sheet["name"], "rows": sheet["row_count"],
        "text_column": sheet["suggested_text_column"], "id_column": sheet["suggested_id_column"],
        "type_column": sheet["suggested_type_column"],
        "columns": ", ".join(f"{col['key']}: {col['label']}" for col in sheet["columns"]),
    } for sheet in workbook_info["sheets"]]))
    rules = engine.load_rules(rules_file)
    requirements = engine.load_requirements(
        requirements_file, sheet_name=SHEET_NAME, text_column=TEXT_COLUMN,
        id_column=ID_COLUMN, type_column=TYPE_COLUMN,
    )
    if MAX_REQUIREMENTS:
        requirements = requirements[:MAX_REQUIREMENTS]
    print(f"Selected {len(requirements)} requirements and {len(rules)} rules.")
    display(pd.DataFrame(requirements).head(5))
    display(pd.DataFrame(rules).head(5))
''')
markdown('''
    ## 7. Install and start Ollama inside Colab
    The official installer may mention that systemd is unavailable. This notebook starts its own
    process instead. Do not use `systemctl`, install GPU drivers, or expose a public port.
''')
code('''
    BASE_URL = "http://127.0.0.1:11434"
    if not shutil.which("ollama"):
        if not shutil.which("zstd"):
            subprocess.run(["apt-get", "update", "-qq"], check=True)
            subprocess.run(["apt-get", "install", "-y", "-qq", "zstd"], check=True)
        installer = ROOT / "ollama-install.sh"
        response = httpx.get("https://ollama.com/install.sh", follow_redirects=True, timeout=60)
        response.raise_for_status()
        installer.write_text(response.text, encoding="utf-8")
        subprocess.run(["bash", str(installer)], check=True)
    print(subprocess.check_output(["ollama", "--version"], stderr=subprocess.STDOUT, text=True).strip())
    models_dir = ROOT / "models"
    models_dir.mkdir(exist_ok=True)
    try:
        available = httpx.get(BASE_URL + "/api/version", timeout=3).is_success
    except httpx.RequestError:
        available = False
    if not available:
        server_env = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_MODELS": str(models_dir),
                      "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
                      "OLLAMA_CONTEXT_LENGTH": str(NUM_CTX), "OLLAMA_KEEP_ALIVE": "30m",
                      "OLLAMA_FLASH_ATTENTION": "1", "CUDA_VISIBLE_DEVICES": "0"}
        server_log = (ROOT / "ollama-server.log").open("a", encoding="utf-8")
        ollama_process = subprocess.Popen(["ollama", "serve"], env=server_env,
                                         stdout=server_log, stderr=subprocess.STDOUT)
        for attempt in range(120):
            if ollama_process.poll() is not None:
                raise RuntimeError("Ollama exited. Inspect /content/reqcheck_collab/ollama-server.log.")
            try:
                if httpx.get(BASE_URL + "/api/version", timeout=2).is_success:
                    break
            except httpx.RequestError:
                pass
            time.sleep(1)
        else:
            raise RuntimeError("Ollama did not become ready. Inspect ollama-server.log.")
    version_response = httpx.get(BASE_URL + "/api/version", timeout=10)
    version_response.raise_for_status()
    ollama_version = version_response.json()["version"]
    version_match = re.search(r"(\\d+)\\.(\\d+)\\.(\\d+)", ollama_version)
    if not version_match or tuple(map(int, version_match.groups())) < (0, 40, 4):
        raise RuntimeError("Install Ollama 0.40.4 or newer, restart this runtime, and rerun the notebook.")
    print("Ollama ready:", ollama_version, BASE_URL)
''')
markdown('''
    ## 8. Pull the Decision model and set a bounded context
    This can take several minutes and downloads roughly 9.5, 20, or 30 GB. A derived local model
    sets `num_ctx` without changing or requantizing the weights. Both source and derived model
    must advertise `decision`. No generation temperature or `num_predict` settings are used.
''')
code('''
    def ollama_stream(path, payload):
        previous = None
        with httpx.stream("POST", BASE_URL + path, json=payload, timeout=TIMEOUT_SECONDS) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.strip():
                    continue
                event = json.loads(line)
                if event.get("error"):
                    raise RuntimeError(event["error"])
                status = event.get("status", "Working")
                percent = int(event.get("completed", 0) / event["total"] * 100) if event.get("total") else None
                marker = (status, percent // 10 if percent is not None else None)
                if marker != previous:
                    print(status + (f" — {percent}%" if percent is not None else ""))
                    previous = marker
                if status == "success":
                    return
        raise RuntimeError("Ollama stopped before reporting success. Retry this cell to resume.")

    cached_response = httpx.get(BASE_URL + "/api/tags", timeout=30)
    cached_response.raise_for_status()
    cached_names = {item["name"] for item in cached_response.json().get("models", [])}
    if source_model not in cached_names and shutil.disk_usage(models_dir).free < int(download_gb * 1.2 * 10**9) + 2 * 2**30:
        raise RuntimeError("Not enough runtime disk for this download. Choose a smaller explicit model or a larger runtime.")
    ollama_stream("/api/pull", {"model": source_model, "stream": True})
    def require_decision(name):
        response = httpx.post(BASE_URL + "/api/show", json={"model": name}, timeout=60)
        response.raise_for_status()
        info = response.json()
        if "decision" not in info.get("capabilities", []) or info.get("remote_model") or info.get("remote_host"):
            raise RuntimeError(f"{name} is not an installed local Decision model. No chat fallback is used.")
        return info
    source_info = require_decision(source_model)
    model = "reqcheck-colab-" + re.sub(r"[^a-z0-9_-]", "-", source_model.lower()) + f"-ctx{NUM_CTX}"
    ollama_stream("/api/create", {"model": model, "from": source_model,
                                 "parameters": {"num_ctx": NUM_CTX}, "stream": True})
    model_info = require_decision(model)
    tags_response = httpx.get(BASE_URL + "/api/tags", timeout=30)
    tags_response.raise_for_status()
    tags = tags_response.json()["models"]
    resolved = next(item for item in tags if item["name"] in {model, model + ":latest"})
    model = resolved["name"]
    model_digest = resolved["digest"]
    runtime_info = {"source_model": source_model, "model": model, "model_digest": model_digest,
                    "ollama_version": ollama_version, "gpu": gpu_name,
                    "num_ctx": NUM_CTX, "batch_size": BATCH_SIZE,
                    "input_sha256": hashlib.sha256(requirements_file.read_bytes()).hexdigest(),
                    "rules_sha256": hashlib.sha256(rules_file.read_bytes()).hexdigest()}
    print("Review model:", model)
    display(JSON(runtime_info))
''')
markdown('''
    ## 9. Smoke test: one requirement, two rules
    This checks connectivity, native score validation, and GPU use. Its two-rule score is **not**
    the full checklist result. If it fails or uses CPU offloading, resolve that before the full run.
''')
code('''
    smoke_dir = OUTPUT_ROOT / "smoke_tests" / uuid.uuid4().hex[:12]
    smoke = engine.run_review(
        requirements[:1], rules[:2], model, smoke_dir, base_url=BASE_URL,
        batch_size=min(BATCH_SIZE, 2), timeout=TIMEOUT_SECONDS, resume=False,
        model_digest=model_digest, filename=requirements_file.name,
    )
    display(pd.DataFrame(smoke["results"])[["id", "row", "score", "status", "error"]])
    if smoke["status"] != "completed" or any(row["status"] != "completed" for row in smoke["results"]):
        raise RuntimeError("Smoke test failed. Inspect its calls.jsonl and Ollama server log before proceeding.")
    ps_response = httpx.get(BASE_URL + "/api/ps", timeout=30)
    ps_response.raise_for_status()
    placement = next((item for item in ps_response.json().get("models", []) if item.get("name") == model), None)
    display(JSON(placement or {}))
    subprocess.run(["ollama", "ps"], check=True)
    if not placement or placement.get("size_vram", 0) <= 0:
        raise RuntimeError("The model did not report GPU placement. Inspect ollama-server.log and nvidia-smi.")
    if placement.get("size_vram", 0) < placement.get("size", 0) * 0.98:
        raise RuntimeError("The model appears to use CPU offloading. Read ollama ps, choose a larger GPU "
                           "or a smaller explicit model/context, and rerun before the full review.")
    print("Smoke test passed. The full review below uses all selected rules.")
    smoke_signature = (model_digest, NUM_CTX, BATCH_SIZE)
''')
markdown('''
    ## 10. Review all selected requirements and checkpoint each row
    Run this cell once. Interrupting it saves completed rows and a partial report. Rerunning with
    the same output directory resumes; changing the model, inputs or rules requires a **new OUTPUT_NAME**.
    `RETRY_FAILED=True` retries previously failed rows. Successful rows are not requested again.
    Checkpoints are only persistent across runtime loss when stored on Drive or downloaded first.
''')
code('''
    if globals().get("smoke_signature") != (model_digest, NUM_CTX, BATCH_SIZE):
        raise RuntimeError("Run and pass the smoke-test cell with the current model/settings before the full review.")
    output_dir.mkdir(parents=True, exist_ok=True)
    runtime_path = output_dir / "runtime.json"
    if runtime_path.exists():
        prior = json.loads(runtime_path.read_text(encoding="utf-8"))
        keys = ["model_digest", "input_sha256", "rules_sha256", "num_ctx", "batch_size"]
        if any(prior.get(key) != runtime_info.get(key) for key in keys):
            raise ValueError("This output folder belongs to different model/inputs/settings. Choose a new OUTPUT_NAME.")
    runtime_path.write_text(json.dumps(runtime_info, indent=2), encoding="utf-8")
    def show_progress(done, total, result):
        print(f"{done}/{total} | row {result['row']} | {result['id']} | {result['status']} | score {result['score']}")
    review = engine.run_review(
        requirements, rules, model, output_dir, base_url=BASE_URL,
        batch_size=BATCH_SIZE, timeout=TIMEOUT_SECONDS, resume=True,
        retry_failed=RETRY_FAILED, model_digest=model_digest,
        filename=requirements_file.name, progress=show_progress,
    )
    print("Status:", review["status"])
    print("Output folder:", output_dir)
    display(pd.DataFrame(review["results"])[["id", "row", "score", "status", "error"]])
    if review.get("error"):
        print("Review notice:", review["error"])
''')
markdown('''
    ## 11. Inspect API JSON and download outputs
    `calls.jsonl` records the actual request and response/error events for each attempt.
    Reports use 1–6 scores, and failed rows remain blank rather than receiving substitute scores.
    Download the ZIP before disconnecting if you did not enable Drive.
''')
code('''
    calls_path = output_dir / "calls.jsonl"
    if calls_path.exists():
        with calls_path.open(encoding="utf-8") as handle:
            for index, line in enumerate(handle):
                if index >= 2:
                    break
                display(JSON(json.loads(line)))
    if output_dir.exists():
        for path in sorted(output_dir.iterdir()):
            if path.is_file():
                print(path.name, f"{path.stat().st_size:,} bytes")
    DOWNLOAD_ZIP = True # @param {type:"boolean"}
    if DOWNLOAD_ZIP and output_dir.exists():
        from google.colab import files
        archive = shutil.make_archive(str(ROOT / (OUTPUT_NAME + "-results")), "zip", root_dir=output_dir)
        files.download(archive)
''')
markdown('''
    ## 12. Optional: stop the model and notebook-owned server
    Leave this disabled until you finish. It does not delete downloaded model weights or outputs.
''')
code('''
    STOP_OLLAMA = False # @param {type:"boolean"}
    if STOP_OLLAMA:
        subprocess.run(["ollama", "stop", model], check=False)
        if "ollama_process" in globals() and ollama_process.poll() is None:
            ollama_process.terminate()
            ollama_process.wait(timeout=30)
        if "server_log" in globals():
            server_log.close()
        print("Stopped notebook-owned Ollama processes. Outputs remain in", OUTPUT_ROOT)
''')
markdown('''
    ## Sources and troubleshooting
    Verified 2026-12-08. [Ollama Linux installation](https://docs.ollama.com/linux),
    [Nimble tags](https://ollama.com/library/nimble/tags), [Clef tags](https://ollama.com/library/clef/tags),
    [Decision API](https://docs.ollama.com/api/systemone.md), [context memory](https://docs.ollama.com/context-length),
    [Colab limits](https://research.google.com/colaboratory/faq.html).

    * **No GPU / insufficient memory:** choose a suitable GPU runtime, reconnect and rerun. GPU types are not guaranteed.
    * **400 / context too small:** inspect `calls.jsonl`; reduce BATCH_SIZE or increase NUM_CTX if VRAM allows.
      Use a new output folder when settings change. Do not remove criteria descriptions.
    * **404 / missing decision capability:** verify the exact explicit tag and Ollama >=0.40.4; do not switch to `/api/chat`.
    * **Long delay / memory error:** check `ollama ps`, `nvidia-smi`, and `ROOT / 'ollama-server.log'`.
      Runtime memory exceeds the model download size. Try fewer rules per request before changing precision.
    * **Disconnected runtime:** reconnect, rerun setup/pull/preview/smoke, select the same Drive output directory,
      and rerun the full-review cell. Model weights on deleted runtime disks must be downloaded again.
    * **Rule needing other documents:** this notebook assesses only the supplied requirement text, as the app does.
      It does not establish technical correctness or cross-document consistency.
''')

for index, cell in enumerate(cells):
    cell["id"] = f"reqcheck-{index:02d}"
notebook = {"nbformat": 4, "nbformat_minor": 5,
            "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                         "language_info": {"name": "python"},
                         "colab": {"name": "reqcheck_ollama_colab.ipynb", "provenance": []},
                         "accelerator": "GPU"}, "cells": cells}
(HERE / "reqcheck_ollama_colab.ipynb").write_text(json.dumps(notebook, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
(HERE / "bundle_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
print(f"Created {len(cells)} cells in {HERE / 'reqcheck_ollama_colab.ipynb'}")
