# Validation

Validated on 8 December 2026 without downloading a model or using a GPU.

- Jupyter `nbformat` schema validation passed.
- All 12 code cells parse as Python; the notebook has 26 cells in total.
- All six embedded files restore with matching SHA-256 hashes.
- The embedded workbook loads 32 requirements and the checklist loads 48 rules.
- All 23 offline tests passed. The notebook integration test simulates GPU detection, cached model pulling, native Decision API requests with six criteria per rule, the smoke test, the full 32-row review, 1–6 Excel export, and checkpoint resume without duplicate calls.
- The exported `EMBEDDED_FILES.py` matches the notebook restore cell. Rerunning it refreshes cached Python modules, restores the supplied six-level criteria/policy, and clears the previous smoke-test approval. Both dictionary assignments match the regenerated hash manifest.

The generated notebook has not been executed on Google's Colab service. GPU availability, actual model loading, latency, and decision quality must be checked in the assigned Colab runtime using its smoke-test cell.

To regenerate after editing the helper or bundled data:

```bash
python collab/build_notebook.py
python collab/validate_notebook.py
python -m pytest collab/tests -q
```

The offline scripts need Python 3.11+, `httpx`, `openpyxl`, `defusedxml`, and `pytest`. Jupyter schema validation additionally needs `nbformat`.
