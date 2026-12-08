"""Execute the generated Colab workflow offline with simulated GPU/Ollama I/O."""

from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import ModuleType, SimpleNamespace

import httpx
from openpyxl import load_workbook


COLLAB = Path(__file__).resolve().parents[1]


@contextmanager
def isolated_engine_modules():
    names = ("reqcheck_colab", "notebook_support", "notebook_support.workbooks", "notebook_support.reports")
    saved = {name: sys.modules[name] for name in names if name in sys.modules}
    for name in names:
        sys.modules.pop(name, None)
    try:
        yield
    finally:
        for name in names:
            sys.modules.pop(name, None)
        sys.modules.update(saved)


def test_generated_notebook_runs_preview_pull_smoke_full_and_resume_offline(tmp_path, monkeypatch):
    notebook = json.loads((COLLAB / "reqcheck_ollama_colab.ipynb").read_text(encoding="utf-8"))
    sources = ["".join(cell["source"]) for cell in notebook["cells"] if cell["cell_type"] == "code"]
    assert len(sources) >= 10
    runtime = tmp_path / "runtime"
    scope = {"__name__": "__main__"}
    observed = {"native_calls": [], "stopped": [], "streams": [], "shown": [], "created": None}

    class Frame:
        def __init__(self, data):
            self.data = data
        def head(self, count):
            return Frame(self.data[:count])
        def __getitem__(self, columns):
            return Frame([{column: row[column] for column in columns} for row in self.data])

    pandas = ModuleType("pandas")
    pandas.DataFrame = Frame
    display_module = ModuleType("IPython.display")
    display_module.display = lambda value: observed["shown"].append(value)
    display_module.JSON = lambda value: value
    ipython = ModuleType("IPython")
    ipython.__path__ = []
    ipython.display = display_module
    monkeypatch.setitem(sys.modules, "pandas", pandas)
    monkeypatch.setitem(sys.modules, "IPython", ipython)
    monkeypatch.setitem(sys.modules, "IPython.display", display_module)

    def run(command, **kwargs):
        if command[:3] == [sys.executable, "-m", "pip"]:
            return SimpleNamespace(returncode=0)
        if command[:2] == ["ollama", "stop"]:
            observed["stopped"].append(command[2])
            return SimpleNamespace(returncode=0)
        if command == ["ollama", "ps"]:
            return SimpleNamespace(returncode=0)
        raise AssertionError(f"Unexpected subprocess: {command!r}")

    def check_output(command, **kwargs):
        if command[0] == "nvidia-smi":
            # A setup rerun must unload its own old alias before measuring VRAM.
            assert observed["stopped"] == ["reqcheck-colab-prior:latest"]
            return "Test NVIDIA GPU, 16384, 15360\n"
        if command == ["ollama", "--version"]:
            return "ollama version is 0.40.21\n"
        raise AssertionError(f"Unexpected command: {command!r}")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "check_output", check_output)
    monkeypatch.setattr(shutil, "which", lambda executable: f"/test/bin/{executable}")
    # Cache-aware disk guard must permit a previously downloaded model even with
    # less free disk than would be required for a fresh 9.5 GB download.
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(free=500 * 1024**2))

    def reply(method, url, body):
        return httpx.Response(200, json=body, request=httpx.Request(method, url))

    def get(url, **kwargs):
        path = httpx.URL(url).path
        if path == "/api/version":
            return reply("GET", url, {"version": "0.40.21"})
        if path == "/api/tags":
            models = [{"name": "nimble:9b-q8_0", "digest": "sha256:source", "size": 9_500_000_000}]
            if observed["created"]:
                models.append({"name": observed["created"] + ":latest", "digest": "sha256:derived", "size": 9_500_000_000})
            return reply("GET", url, {"models": models})
        if path == "/api/ps":
            if observed["created"]:
                return reply("GET", url, {"models": [{"name": observed["created"] + ":latest", "size": 10_000_000_000, "size_vram": 10_000_000_000}]})
            return reply("GET", url, {"models": [{"name": "reqcheck-colab-prior:latest"}, {"name": "unrelated:latest"}]})
        raise AssertionError(f"Unexpected GET: {url}")

    def post(url, *, json, **kwargs):
        assert httpx.URL(url).path == "/api/show"
        assert json["model"] in {"nimble:9b-q8_0", observed["created"]}
        return reply("POST", url, {"capabilities": ["decision"]})

    @contextmanager
    def stream(method, url, *, json, **kwargs):
        path = httpx.URL(url).path
        observed["streams"].append((path, json))
        assert method == "POST"
        if path == "/api/pull":
            assert json == {"model": "nimble:9b-q8_0", "stream": True}
        elif path == "/api/create":
            assert json["from"] == "nimble:9b-q8_0"
            assert json["parameters"] == {"num_ctx": 8192}
            observed["created"] = json["model"]
        else:
            raise AssertionError(f"Unexpected streaming API: {url}")
        yield SimpleNamespace(raise_for_status=lambda: None,
                              iter_lines=lambda: iter(['{"status":"pulling manifest"}', '{"status":"success"}']))

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx, "stream", stream)
    original_client = httpx.Client

    def native_api(request):
        assert request.url.path == "/v1/systemone"
        payload = json.loads(request.content)
        observed["native_calls"].append(payload)
        assert len(payload["questions"]) <= 4
        assert len(request.content) <= 65536
        assert all(question["type"] == "score" and len(question["criteria"]) == 6
                   for question in payload["questions"].values())
        return httpx.Response(200, json={"model": payload["model"], "answers": {
            key: {"type": "score", "score": 4, "confidence": .9} for key in payload["questions"]},
            "usage": {"input_tokens": 100, "output_tokens": 1}})

    def client(**kwargs):
        kwargs["transport"] = httpx.MockTransport(native_api)
        return original_client(**kwargs)
    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(sys, "path", list(sys.path))
    with isolated_engine_modules():
        # Only substitute the runtime root. Every other executable statement is
        # taken directly from the generated notebook, including embedded files.
        root_assignment = 'ROOT = Path("/content/reqcheck_collab")'
        assert root_assignment in sources[1]
        for index, source in enumerate(sources[:10]):
            source = source.replace(root_assignment, f"ROOT = Path({str(runtime)!r})")
            exec(compile(source, f"<notebook-cell-{index}>", "exec"), scope)

        assert Path(scope["engine"].__file__).resolve() == runtime / "reqcheck_colab.py"
        assert scope["source_model"] == "nimble:9b-q8_0"
        assert observed["stopped"] == ["reqcheck-colab-prior:latest"]
        assert len(scope["requirements"]) == 32 and len(scope["rules"]) == 48
        assert scope["smoke"]["status"] == "completed"
        assert len(scope["smoke"]["results"][0]["rules"]) == 2
        review = scope["review"]
        assert review["status"] == "completed" and review["completed"] == 32
        assert len(review["results"]) == 32
        assert all(item["score"] == 5 and len(item["rules"]) == 48 for item in review["results"])
        assert len(observed["native_calls"]) == 1 + 32 * 12
        checkpoint = json.loads(Path(review["checkpoint_path"]).read_text())
        assert checkpoint["model_digest"] == "sha256:derived"
        assert checkpoint["status"] == "completed"
        assert len(checkpoint["job"]["results"]) == 32
        book = load_workbook(review["report_path"])
        assert book["Results"]["F7"].value == 5
        assert book["Results"]["F6"].value == "Quality score (1-6)"
        assert book["Results"].max_row == 38
        book.close()
        # Reexecuting only the actual full-review cell must resume without any
        # additional model requests or a new review/report identity.
        count = len(observed["native_calls"])
        exec(compile(sources[9], "<notebook-full-review-resume>", "exec"), scope)
        assert scope["review"]["report_path"] == review["report_path"]
        assert len(observed["native_calls"]) == count
