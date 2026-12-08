# Run Reqcheck on a Google Colab GPU

Prepared on **8 December 2026**. Open [reqcheck_ollama_colab.ipynb](reqcheck_ollama_colab.ipynb) in [Google Colab](https://colab.research.google.com/). The notebook runs a genuine Ollama **Decision** model inside your Colab runtime and evaluates the provided requirements against the weighted rules using the supplied six-level severity rubric. Its exported scores are **1–6**.

The notebook is self-contained. It includes the supplied `WORD_M3-MLE-NTA-DCS-RPT-000027-Design Basis Report GW3-Preview-Room.xlsx` and `rules.xlsx`, plus the Python helpers it needs. You do not need to upload this repository, install Docker, or keep your PC's Ollama running. You can optionally replace either workbook in the notebook.

“Local Ollama” here means local to the **Colab virtual machine**. The Excel content is processed on Google's infrastructure, not on your PC. The notebook contains the embedded Excel files, so sharing the notebook also shares those files. Colab documents that notebook contents and saved outputs are included when a notebook is shared. [Colab FAQ](https://research.google.com/colaboratory/faq.html)

## 1. Open the notebook and enable a GPU

1. Go to [Colab](https://colab.research.google.com/).
2. Choose **File → Upload notebook** and select `collab/reqcheck_ollama_colab.ipynb` from your PC.
3. Choose **Runtime → Change runtime type**. Keep **Python 3**, select a **GPU** hardware accelerator, and save.
4. Connect to the runtime. Run the notebook cells in order, stopping at the configuration cell to review your settings.
5. Check the GPU inspection output. It should show an NVIDIA GPU and its available graphics memory. If it says no GPU is available, change the runtime type or try again when Colab offers a GPU.

Colab does not guarantee a particular GPU, availability, or uninterrupted runtime duration. Paid plans can offer more resources but do not make a specific model fit automatically. The notebook checks the GPU actually assigned to your session. [Colab resource limits](https://research.google.com/colaboratory/faq.html#resource-limits)

## 2. Choose a model and settings

Start with these configuration values:

```python
SOURCE_MODEL = "auto"
NUM_CTX = 8192
BATCH_SIZE = 4
USE_DRIVE = False
OUTPUT_NAME = "full_review_six_levels"
```

`auto` chooses from the **free GPU memory reported in your session**: at least 46 GiB selects `clef:27b-q8_0`; otherwise at least 30 GiB selects `clef:27b-q4_K_M`; otherwise at least 14 GiB selects `nimble:9b-q8_0`. A typical 16 GB or 24 GB assignment therefore starts with Nimble 9B Q8, while larger assignments can use Clef 27B. These are conservative starting estimates; the notebook still tests the selected model. It does not silently switch to a smaller model after a loading failure.

Nimble is a 9B Decision model, larger than your PC's 4B model, published under Apache 2.0. The notebook uses `/v1/systemone`, rather than asking a chat model to invent a JSON score. [Nimble model card](https://ollama.com/library/nimble)

These are candidates for different memory budgets:

| Explicit `SOURCE_MODEL` | Published download size | Suggested free GPU memory | When to use it |
|---|---:|---:|---|
| `nimble:9b-q8_0` | 9.5 GB | At least 14 GiB | Starting point for 16 GB/24 GB GPU assignments; small batches and modest context. |
| `kev:9b-q8_0` | 9.5 GB | At least 14 GiB | Optional comparison with a larger member of the Kev family used on your PC. |
| `clef:27b-q4_K_M` | 20 GB | At least 30 GiB | Try a larger 27B Decision model when more GPU memory is available. |
| `clef:27b-q8_0` | 30 GB | At least 46 GiB | Larger 27B model with less weight compression than Q4. |

Download sizes come from the official [Nimble tags](https://ollama.com/library/nimble/tags) and [Clef tags](https://ollama.com/library/clef/tags). GPU memory thresholds are conservative **estimates**, not measured guarantees. Runtime buffers, context, images, and other GPU activity consume additional memory. Clef is also published under Apache 2.0. [Clef model card](https://ollama.com/library/clef)

The explicit [Kev 9B Q8 tag](https://ollama.com/library/kev:9b-q8_0) is a 9.5 GB GGUF Decision model with Apache 2.0 license texts; select it manually to compare the same model family at a larger size.

Use the explicit tags above. **MLX** assets are for Apple Silicon and are not the NVIDIA/Linux model variants used here. Do not select `:cloud` tags: this workflow downloads the model into Colab and performs inference there.

`NUM_CTX` limits the loaded context. `BATCH_SIZE` is the maximum number of rule questions in one request; every requirement still receives all the rules. Four rules per request reduces the input and memory pressure compared with submitting all 48 together. The helper also enforces the Decision API's request-size limit. Every score question retains its own complete criteria array, as required by the API. [System One API](https://docs.ollama.com/api/systemone.md)

Larger contexts need more memory. Start at 8,192 tokens and increase only if your actual input needs it and the GPU has room. A larger model or higher precision is not a guarantee of better decisions for your requirements; compare a few known examples before committing a long run. [Ollama context settings](https://docs.ollama.com/context-length)

## 3. Install Ollama, pull the model, and verify it

Run the notebook's installation and server cells. They install Ollama from its official source and start `ollama serve` as a background process. This avoids relying on `systemd` in a notebook runtime. The server binds to `127.0.0.1:11434` and is used by the notebook; no public tunnel is needed.

The model cell pulls the selected source tag, verifies that it advertises the **decision** capability, and creates a local model variant with the configured context. The initial download may take several minutes. Ollama resumes available partial downloads when you pull the same tag again.

For reference, the equivalent basic Linux commands are:

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama --version
ollama serve
```

`ollama serve` occupies that terminal; run the next commands in a second terminal. In Colab, use the supplied background-server cell instead of running this blocking command as a cell. [Official Linux installation](https://docs.ollama.com/linux)

```bash
ollama pull nimble:9b-q8_0
ollama list
ollama show nimble:9b-q8_0
```

The `show` output must include `decision`. Use a recent Ollama release; this notebook requires version **0.40.4 or later**. It checks compatibility before scoring.

A context-specific local variant can also be created manually:

```bash
cat > Modelfile <<'EOF'
FROM nimble:9b-q8_0
PARAMETER num_ctx 8192
EOF
ollama create reqcheck-colab -f Modelfile
ollama show reqcheck-colab
```

This creates a local configuration based on the downloaded weights. It does not retrain the model. The notebook checks the resulting capability as well. [Ollama Modelfile reference](https://docs.ollama.com/modelfile)

After the first test call, inspect GPU placement:

```bash
ollama ps
nvidia-smi
```

`100% GPU` in `ollama ps` indicates full GPU placement. A CPU/GPU split means part of the model is offloaded, which can make calls slower. The notebook also prints loaded-model information from `/api/ps`. [Running-model API](https://docs.ollama.com/api/ps), [placement guidance](https://docs.ollama.com/context-length)

## 4. Check the Excel selection

Run the input and preview cells. They extract the embedded workbook and rules into the Colab session, detect a likely requirement sheet, and show the selected columns and a preview.

Leave `SHEET_NAME = None` and `TEXT_COLUMN = None` for automatic sheet/text detection. Leave `ID_COLUMN = "auto"` and `TYPE_COLUMN = "auto"` for automatic optional-column detection; set either optional column to `None` to disable it. To override a mapping, set the sheet's exact name or an Excel column letter such as `"B"` or `"C"`, then rerun the selection cell. A selected Type column restricts the review to rows labeled `Requirement`, `Requirements`, or `Req`.

The preview is only a preview: it does not limit the full run. The provided rule workbook is the authoritative checklist. Each successful requirement receives all rules, individual scores from **1 to 6**, and their weighted mean. Native scores from 0 to 5 receive +1; fractional scores remain fractional. Failed rows remain visibly failed and do not receive substitute scores.

## 5. Run one requirement, then the full workbook

Run the **smoke test** first. It submits the first requirement against the first two rules to check the API connection and GPU placement. It is not a complete quality review. Each test uses its own directory under `smoke_tests`, so it does not replace or change the full-review checkpoint. Check that the request succeeds, the model is on the GPU, and the sample Excel report opens.

Then run the **full review** cell. It processes requirements sequentially and checkpoints after each row. Keep the notebook open while it runs. To stop manually, interrupt the running cell; completed results are retained when the interruption is handled. A forced Colab runtime deletion can only preserve data already saved outside the runtime.

To continue an interrupted run, keep the same model, inputs, rules, selection, and output directory, restart the server if necessary, and rerun the review cell. The checkpoint is checked against the run configuration. Use a different `OUTPUT_NAME` when comparing another model or changing the rules, rather than mixing results from different runs.

## 6. Save the results

The output cells provide an Excel report, JSON results, a checkpoint, and JSONL API traces containing requests and responses. The default full-review directory is `/content/reqcheck_collab/outputs/full_review_six_levels`. The notebook offers a download of the generated outputs. These files can contain the requirement text, so keep them with the same care as the input workbook.

For a longer run, set `USE_DRIVE = True` **before running the output-directory cell** and authorize the normal Google Drive mount prompt. The default `DRIVE_ROOT` is `/content/drive/MyDrive/Reqcheck`; full-review outputs then go under its `outputs/full_review_six_levels` directory. Otherwise outputs remain in the temporary Colab runtime and must be downloaded before the session is deleted. Notebook files saved to Drive do not automatically preserve arbitrary runtime files. [Colab execution and storage FAQ](https://research.google.com/colaboratory/faq.html)

Model downloads are kept in the runtime's local disk for performance. A new runtime normally needs another pull. Results stored on Drive can still be resumed after the same model has been pulled again.

## Troubleshooting

| Symptom | Action |
|---|---|
| No GPU / insufficient GPU memory | Select a GPU runtime; start with Nimble 9B Q8. A 27B model needs more memory. |
| Server connection refused | Rerun the background-server cell and inspect its log output. |
| Model or endpoint not found | Check the exact tag, rerun the pull cell, and verify the Ollama version. |
| Missing `decision` capability | Select a Decision model from the table; an ordinary Qwen chat tag is not a substitute. |
| Out-of-memory error | Reduce `BATCH_SIZE` to 1 or 2, retain a context large enough for the input, or choose a smaller model. Restart the runtime if GPU memory is stuck. |
| Context/input-limit error | Reduce the rule batch size. If one rule and requirement still exceed context, increase `NUM_CTX` only when memory permits. Inputs are not silently shortened. |
| Slow calls / CPU offloading | Inspect `ollama ps`; choose a model that fits with context and buffers. |
| Checkpoint configuration mismatch | Restore the original settings or choose a new `OUTPUT_NAME` for a separate run. |
| Runtime disconnected | Reconnect or start a new GPU runtime, rerun setup and the model pull, then resume from a Drive checkpoint. |

The local model calls do not require a TypeSafe key or an Ollama cloud plan. Any paid Colab usage is governed by your Google plan. This notebook is an interactive Colab workflow; it does not expose Colab as a remote API for the desktop app.

## Paste updated embedded files into an existing notebook

1. Open `collab/EMBEDDED_FILES.py` and copy its **entire contents**.
2. Replace the complete **Restore bundled files** code cell in your Colab notebook with that text. It contains `EMBEDDED_FILES`, the matching `EMBEDDED_MANIFEST`, restoration, and module reloading. Run the cell; it should print **Loaded 6 scoring levels**.
3. Use a new `OUTPUT_NAME`, such as `full_review_six_levels`, and rerun the output-directory cell. Old checkpoints belong to the previous rubric and cannot be combined with this run.
4. Rerun the Excel preview, smoke test, and full-review cells. The model weights do not need to be downloaded again if the same model remains available.

For replacing only the two dictionary assignments, `embedded_files_assignments.py` contains both. Prefer replacing the full cell so Python reloads the updated helper in an existing session. Both files are generated by `build_notebook.py`, along with the notebook and hash manifest.

The supplied `REVIEW_POLICY` is stored verbatim. It still says **score 10 and mark N/A**, although this rubric has six levels and exports 1–6. The typed Decision score API returns scores/probabilities rather than quoted violations, severity counts, or an explicit N/A flag. The notebook does not fabricate these fields; N/A and full compliance share the highest criterion.
