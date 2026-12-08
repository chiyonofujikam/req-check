"""Validate notebook packaging and run safe cells offline; never install/pull a model."""

import ast
import base64
import hashlib
import json
from pathlib import Path
import runpy
import sys
import tempfile

HERE = Path(__file__).resolve().parent
runpy.run_path(str(HERE / "build_notebook.py"))
notebook = json.loads((HERE / "reqcheck_ollama_colab.ipynb").read_text(encoding="utf-8"))
assert notebook["nbformat"] == 4 and notebook["nbformat_minor"] == 5
assert len({cell["id"] for cell in notebook["cells"]}) == len(notebook["cells"])
code_cells = [cell for cell in notebook["cells"] if cell["cell_type"] == "code"]
for cell in code_cells:
    assert cell["execution_count"] is None and cell["outputs"] == []
    ast.parse(cell["source"], filename=cell["id"])

configuration = next(cell["source"] for cell in code_cells if "# @title Review settings" in cell["source"])
bootstrap = next(cell["source"] for cell in code_cells if "EMBEDDED_FILES = " in cell["source"])
assert (HERE / "EMBEDDED_FILES.py").read_text(encoding="utf-8").strip() == bootstrap.strip()
ast.parse((HERE / "embedded_files_assignments.py").read_text(encoding="utf-8"))
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    namespace = {"ROOT": root, "sys": sys, "Path": Path, "hashlib": hashlib}
    exec(compile(configuration, "configuration", "exec"), namespace)
    exec(compile(bootstrap, "bootstrap", "exec"), namespace)
    for name, metadata in namespace["EMBEDDED_MANIFEST"].items():
        restored = (root / name).read_bytes()
        assert restored == (HERE / name).read_bytes()
        assert hashlib.sha256(restored).hexdigest() == metadata["sha256"]
    engine = namespace["engine"]
    assert len(engine.CRITERIA) == 6
    assert engine.CRITERIA[0] == "1: Fails. At least one critical issue, or the rule's intent is not addressed at all."
    assert "score 10 and mark N/A" in engine.REVIEW_POLICY  # Preserve the user's policy verbatim.
    # Replacing the cell must refresh an already imported module, not keep cached values.
    expected_policy = engine.REVIEW_POLICY
    engine.CRITERIA = ["stale cached criteria"]
    namespace["smoke_signature"] = ("old", 8192, 4)
    exec(compile(bootstrap, "bootstrap-rerun", "exec"), namespace)
    assert len(namespace["engine"].CRITERIA) == 6
    assert namespace["engine"].REVIEW_POLICY == expected_policy
    assert namespace["smoke_signature"] is None
    rules = engine.load_rules(namespace["rules_file"])
    requirements = engine.load_requirements(namespace["requirements_file"])
    assert len(rules) == 48
    assert requirements
    assert all(len(batch["questions"]) <= 4 for batch in engine.build_batches(requirements[0], rules, "nimble:9b-q8_0"))
    print(json.dumps({"cells": len(notebook["cells"]), "code_cells": len(code_cells),
                      "bundled_files": len(namespace["EMBEDDED_FILES"]),
                      "requirements": len(requirements), "rules": len(rules),
                      "embedded_sha256": "all matched", "notebook_code": "all cells parse"}, indent=2))

# Catch accidental over-escaping in the generated (not the builder's) version regex.
server_cell = next(cell["source"] for cell in code_cells if "version_match = " in cell["source"])
regex_assignment = next(node for node in ast.walk(ast.parse(server_cell))
                        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "version_match" for target in node.targets))
import re
pattern = ast.literal_eval(regex_assignment.value.args[0])
assert re.search(pattern, "0.40.21").groups() == ("0", "40", "21")
print("PASS: offline notebook validation; no GPU, Ollama installation, or model request was executed.")
