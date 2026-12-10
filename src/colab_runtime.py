"""Colab runtime setup helpers; assessment logic belongs to ``scoring``.

Importing this module never installs software, starts a server, or pulls a model.
"""

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import psutil


def inspect_hardware(directory):
    """Return measured resources. GPU absence is an ordinary supported state."""
    disk = shutil.disk_usage(directory)
    memory = psutil.virtual_memory()
    gpus = []
    if shutil.which("nvidia-smi"):
        inspected = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if inspected.returncode == 0:
            for line in inspected.stdout.strip().splitlines():
                try:
                    name, total, free = (value.strip() for value in line.split(","))
                    gpus.append(
                        {"name": name, "total_gib": float(total) / 1024, "free_gib": float(free) / 1024}
                    )
                except (ValueError, TypeError):
                    continue
    return {
        "ram_total_gib": memory.total / 2**30,
        "ram_available_gib": memory.available / 2**30,
        "disk_available_gib": disk.free / 2**30,
        "gpus": gpus,
    }


def check_download_resources(hardware, download_gib=9.5, allow_cpu=False):
    """Conservative planning estimates, never a guarantee that a model fits."""
    if download_gib <= 0:
        raise ValueError("Set the expected model download size in GiB before pulling it.")
    if hardware["disk_available_gib"] < download_gib * 1.3 + 2:
        raise RuntimeError(
            "Insufficient runtime disk space. Free disk space or use an existing remote Ollama server."
        )
    gpu_free = max((gpu["free_gib"] for gpu in hardware["gpus"]), default=0)
    if gpu_free >= download_gib * 1.4 and hardware["ram_available_gib"] >= 4:
        return (
            "GPU resources meet the approximate download/run budget. Actual model fit is checked by Ollama."
        )
    if not allow_cpu:
        raise RuntimeError(
            "No GPU with enough free memory for the selected model. Choose a larger GPU runtime, "
            "set ALLOW_CPU=True with sufficient RAM, or connect to a reachable Ollama server."
        )
    if hardware["ram_available_gib"] < download_gib * 1.6 + 2:
        raise RuntimeError(
            "Insufficient available RAM for the estimated CPU budget. Select a smaller installed "
            "decision model explicitly, choose a larger runtime, or use a remote server."
        )
    return "CPU execution selected. It may be slow; increase the timeout and begin with one requirement."


def is_runtime_local(base_url):
    return urlsplit(base_url).hostname in {"localhost", "127.0.0.1", "::1"}


async def ensure_server(base_url, *, install=False, start=False, directory=None):
    """Connect, or explicitly install/start Ollama in a Linux notebook runtime."""
    base_url = base_url.rstrip("/").removesuffix("/v1")
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        try:
            response = await client.get(base_url + "/api/version")
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            pass
    if not is_runtime_local(base_url):
        raise RuntimeError(
            "The configured remote Ollama server is unreachable. Check its URL, networking and "
            "access settings from the Colab runtime. A PC localhost address is not reachable here."
        )
    if not start:
        raise RuntimeError(
            "No reachable Ollama server. Set START_LOCAL_OLLAMA=True or configure a reachable server."
        )
    if os.name != "posix":
        raise RuntimeError(
            "Automatic startup targets Linux Colab. Install/start Ollama for this operating system manually."
        )
    directory = Path(directory or tempfile.gettempdir())
    directory.mkdir(parents=True, exist_ok=True)
    if not shutil.which("ollama"):
        if not install:
            raise RuntimeError(
                "Ollama is not installed. Set INSTALL_OLLAMA=True in Colab or install it manually."
            )
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
            response = await client.get("https://ollama.com/install.sh")
            response.raise_for_status()
        installer = directory / "ollama-install.sh"
        installer.write_bytes(response.content)
        await asyncio.to_thread(subprocess.run, ["sh", str(installer)], check=True)
    parsed = urlsplit(base_url)
    # Bind only to this runtime's loopback interface; do not expose an unauthenticated server.
    environment = {**os.environ, "OLLAMA_HOST": "127.0.0.1:" + str(parsed.port or 11434)}
    log_path = directory / "ollama-server.log"
    with log_path.open("ab") as log:
        process = subprocess.Popen(
            ["ollama", "serve"], stdout=log, stderr=subprocess.STDOUT, env=environment, start_new_session=True
        )
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        for _ in range(30):
            if process.poll() is not None:
                raise RuntimeError(
                    f"Ollama stopped during startup. Inspect {log_path} and update the installation."
                )
            try:
                response = await client.get(base_url + "/api/version")
                response.raise_for_status()
                return response.json()
            except (httpx.HTTPError, ValueError):
                await asyncio.sleep(1)
    raise RuntimeError(f"Ollama did not become ready. Inspect {log_path}, then rerun the connection cell.")


async def ensure_model(
    base_url,
    model,
    *,
    download=False,
    hardware=None,
    download_gib=9.5,
    allow_cpu=False,
    allow_remote_pull=False,
    progress=print,
):
    """Pull only an explicitly selected model, with a pre-download resource check."""
    base_url = base_url.rstrip("/").removesuffix("/v1")
    async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=10), trust_env=False) as client:
        response = await client.get(base_url + "/api/tags")
        response.raise_for_status()
        names = {entry.get("name", entry.get("model")) for entry in response.json().get("models", [])}
        canonical = model if ":" in model.rsplit("/", 1)[-1] else model + ":latest"
        if model in names or canonical in names:
            return canonical
        if not download:
            raise RuntimeError(
                f"{model} is not installed. Set DOWNLOAD_MODEL=True or select an installed decision model."
            )
        if is_runtime_local(base_url):
            if hardware is None:
                raise RuntimeError("Run hardware inspection before downloading a model.")
            progress(check_download_resources(hardware, download_gib, allow_cpu))
        elif not allow_remote_pull:
            raise RuntimeError(
                "Downloading on a remote server requires ALLOW_REMOTE_PULL=True after checking that "
                "server's disk and memory. Colab cannot inspect its resources."
            )
        last_status = None
        async with client.stream(
            "POST", base_url + "/api/pull", json={"model": model, "stream": True}
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                event = json.loads(line)
                if event.get("error"):
                    raise RuntimeError("Ollama model download failed: " + str(event["error"]))
                status = event.get("status")
                if status != last_status:
                    progress(status or "Downloading model")
                    last_status = status
                if status == "success":
                    return canonical
        raise RuntimeError(
            "Model download ended early. Check the connection and rerun to resume available partial data."
        )
