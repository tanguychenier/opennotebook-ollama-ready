#!/usr/bin/env python3
"""
seed.py - one-shot, idempotent provisioning of the Open Notebook stack.

Detects host hardware (RAM, NVIDIA VRAM, Apple Silicon), picks a chat model
that fits, then drives Ollama + Speaches + Open Notebook through their HTTP
APIs to leave the user with an instance that works without any clicks in
Settings:

    1. wait for the three services to be ready
    2. on host Ollama: pull the base chat model + nomic-embed-text, then
       'ollama create' a small-context derived model so it fits in memory
    3. inside Speaches: download Kokoro (TTS) + faster-whisper (STT)
    4. in Open Notebook: register Ollama and Speaches credentials, register
       the language / embedding / TTS / STT models, set every default model
       slot, and rewrite the 6 stock podcast profiles to use Ollama+Kokoro

Cross-platform (Windows / macOS / Linux). Pure standard library, no pip
dependencies. Re-runnable safely.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any, Iterable, Mapping

LOG = logging.getLogger("seed")

# --------------------------------------------------------------------- types

@dataclasses.dataclass(frozen=True)
class HardwareInfo:
    """Snapshot of relevant host capabilities."""
    platform: str
    arch: str
    ram_gb: float
    nvidia_vram_gb: float
    apple_silicon: bool
    budget_gb: float           # memory the chat model is allowed to use
    tier: str                  # one of HARDWARE_TIERS keys


@dataclasses.dataclass(frozen=True)
class Tier:
    """Default model selection for a hardware tier."""
    chat_base: str             # canonical Ollama tag, will be `ollama pull`-ed
    chat: str                  # derived tag with reduced context, built locally
    num_ctx: int               # context window for the derived model


HARDWARE_TIERS: Mapping[str, Tier] = {
    # Conservative thresholds: Ollama on Windows over-allocates, and discrete
    # GPUs share VRAM with the desktop, so we leave room.
    "small":  Tier("llama3.2:1b", "llama3.2:1b-4k",  4096),  # ~2 GB needed
    "medium": Tier("llama3.2:3b", "llama3.2:3b-4k",  4096),  # ~5 GB needed
    "large":  Tier("llama3.1:8b", "llama3.1:8b-8k",  8192),  # ~10 GB needed
    "xlarge": Tier("llama3.1:8b", "llama3.1:8b-16k", 16384), # ~14 GB needed
}

# Map the OpenAI voice ids that ship in the stock podcast profiles to their
# closest Kokoro counterparts.
VOICE_MAP: Mapping[str, str] = {
    "echo":    "am_michael",
    "shimmer": "af_alloy",
    "ash":     "am_eric",
    "nova":    "af_nova",
    "alloy":   "af_alloy",
    "onyx":    "am_onyx",
    "fable":   "bf_emma",
    "sage":    "af_sarah",
}


@dataclasses.dataclass(frozen=True)
class Settings:
    """All knobs the script exposes. Built from env + auto-detection + flags."""
    api_base:    str
    ollama_url:  str
    speaches:    str
    chat_base:   str
    chat_model:  str
    num_ctx:     int
    embed_model: str
    tts_model:   str
    stt_model:   str
    hardware:    HardwareInfo


# ---------------------------------------------------------------- detection

def _read_total_ram_gb() -> float:
    """Cross-platform host RAM in gibibytes."""
    if sys.platform == "win32":
        import ctypes

        class MemStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        status = MemStatus()
        status.dwLength = ctypes.sizeof(MemStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return status.ullTotalPhys / 1024 ** 3
    if sys.platform == "darwin":
        out = subprocess.run(
            ["sysctl", "-n", "hw.memsize"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        return int(out) / 1024 ** 3
    # Linux + everything else: /proc/meminfo
    with open("/proc/meminfo", "r", encoding="ascii") as f:
        for line in f:
            if line.startswith("MemTotal:"):
                kib = int(line.split()[1])
                return kib / 1024 ** 2
    return 0.0


def _read_nvidia_vram_gb() -> float:
    """Largest NVIDIA GPU's total VRAM, or 0 if no nvidia-smi / no GPU."""
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return 0.0
    try:
        out = subprocess.run(
            [nvidia_smi, "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, check=True, timeout=5,
        ).stdout
    except (subprocess.SubprocessError, FileNotFoundError):
        return 0.0
    sizes_mib = [int(x) for x in out.split() if x.strip().isdigit()]
    return (max(sizes_mib) / 1024) if sizes_mib else 0.0


def detect_hardware() -> HardwareInfo:
    """Probe the host and pick a hardware tier."""
    ram = _read_total_ram_gb()
    nv  = _read_nvidia_vram_gb()
    apple_silicon = sys.platform == "darwin" and platform.machine() == "arm64"

    if apple_silicon:
        # Unified memory: budget ~60% of RAM for the LLM.
        budget = ram * 0.6
    elif nv >= 4:
        # Discrete NVIDIA GPU: leave 1 GiB for the system.
        budget = max(0.0, nv - 1.0)
    else:
        # CPU-only: budget ~50% of RAM.
        budget = ram * 0.5

    # Slightly conservative thresholds. Ollama on Windows tends to over-budget,
    # and a discrete GPU shares VRAM with the OS, so we don't push the limits.
    if   budget >= 14: tier = "xlarge"
    elif budget >= 10: tier = "large"
    elif budget >= 6:  tier = "medium"
    else:              tier = "small"

    return HardwareInfo(
        platform=sys.platform,
        arch=platform.machine(),
        ram_gb=round(ram, 1),
        nvidia_vram_gb=round(nv, 1),
        apple_silicon=apple_silicon,
        budget_gb=round(budget, 1),
        tier=tier,
    )


def build_settings(args: argparse.Namespace) -> Settings:
    """Combine env vars, CLI args and auto-detection into final settings."""
    hw = detect_hardware()
    tier = HARDWARE_TIERS[hw.tier]
    return Settings(
        api_base    = os.environ.get("OPEN_NOTEBOOK_API_URL",  args.api_base),
        ollama_url  = os.environ.get("OLLAMA_BASE_URL_HOST",   args.ollama_url),
        speaches    = os.environ.get("SPEACHES_HOST",          args.speaches),
        chat_base   = os.environ.get("CHAT_BASE_MODEL",        tier.chat_base),
        chat_model  = os.environ.get("CHAT_MODEL",             tier.chat),
        num_ctx     = int(os.environ.get("CHAT_NUM_CTX",       str(tier.num_ctx))),
        embed_model = os.environ.get("EMBED_MODEL",            "nomic-embed-text"),
        tts_model   = os.environ.get("TTS_MODEL",              "speaches-ai/Kokoro-82M-v1.0-ONNX"),
        stt_model   = os.environ.get("STT_MODEL",              "Systran/faster-whisper-small"),
        hardware    = hw,
    )


# ----------------------------------------------------------- HTTP/API client

class HttpError(RuntimeError):
    """Wraps an HTTP error with the response body so it shows in logs."""
    def __init__(self, method: str, url: str, code: int, body: str):
        super().__init__(f"{method} {url} -> {code}: {body[:300]}")
        self.code = code
        self.body = body


def _http(method: str, url: str, body: Any | None = None, timeout: int = 60) -> Any:
    headers = {"Accept": "application/json"}
    data: bytes | None = None
    if body is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
        data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raise HttpError(method, url, exc.code, exc.read().decode(errors="replace")) from exc


class OpenNotebook:
    """Thin idempotent client over Open Notebook's REST API."""

    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")

    def _api(self, method: str, path: str, body: Any | None = None) -> Any:
        return _http(method, f"{self.base}/api{path}", body)

    # credentials --------------------------------------------------------

    def credentials(self) -> list[dict]:
        return self._api("GET", "/credentials") or []

    def ensure_credential(
        self,
        *,
        name: str,
        provider: str,
        modalities: Iterable[str],
        **fields: Any,
    ) -> str:
        """Return an existing credential id or create a new one."""
        for c in self.credentials():
            if c["provider"] == provider and c["name"] == name:
                return c["id"]
        body = {"name": name, "provider": provider, "modalities": list(modalities), **fields}
        created = self._api("POST", "/credentials", body)
        LOG.info("  credential created: %s (%s)", name, created["id"])
        return created["id"]

    # models -------------------------------------------------------------

    def models(self) -> list[dict]:
        return self._api("GET", "/models") or []

    def ensure_model(self, *, credential_id: str, provider: str, name: str, model_type: str) -> str:
        for m in self.models():
            if m["name"] == name and m["type"] == model_type:
                return m["id"]
        self._api(
            "POST", f"/credentials/{credential_id}/register-models",
            {"models": [{"name": name, "provider": provider, "model_type": model_type}]},
        )
        for m in self.models():
            if m["name"] == name and m["type"] == model_type:
                return m["id"]
        raise RuntimeError(f"model {name!r}/{model_type!r} not visible after registration")

    def set_defaults(self, **defaults: str | None) -> None:
        self._api("PUT", "/models/defaults", defaults)

    # podcast profiles ---------------------------------------------------

    def update_speaker_profile(self, name: str, *, voice_model_id: str, tts_model_name: str) -> None:
        profile = self._api("GET", f"/speaker-profiles/{name}")
        speakers = list(profile.get("speakers") or [])
        for s in speakers:
            voice = s.get("voice_id")
            if voice in VOICE_MAP:
                s["voice_id"] = VOICE_MAP[voice]
        self._api("PUT", f"/speaker-profiles/{profile['id']}", {
            "name": profile["name"],
            "description": profile.get("description") or "",
            "voice_model": voice_model_id,
            "tts_provider": "openai_compatible",
            "tts_model": tts_model_name,
            "speakers": speakers,
        })

    def update_episode_profile(self, name: str, *, chat_model_id: str, chat_model_name: str) -> None:
        profile = self._api("GET", f"/episode-profiles/{name}")
        self._api("PUT", f"/episode-profiles/{profile['id']}", {
            "name": profile["name"],
            "description": profile.get("description") or "",
            "speaker_config": profile["speaker_config"],
            "default_briefing": profile.get("default_briefing") or "",
            "num_segments": profile.get("num_segments") or 5,
            "outline_llm": chat_model_id,
            "transcript_llm": chat_model_id,
            "outline_provider": "ollama",
            "outline_model": chat_model_name,
            "transcript_provider": "ollama",
            "transcript_model": chat_model_name,
        })


# ----------------------------------------------------------------- Ollama

class Ollama:
    """Wraps the host `ollama` CLI."""

    DEFAULT_PATHS = (
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe"),
        "/usr/local/bin/ollama",
        "/opt/homebrew/bin/ollama",
        "/usr/bin/ollama",
    )

    def __init__(self) -> None:
        self.cli = self._locate()

    @staticmethod
    def _locate() -> str:
        path = shutil.which("ollama")
        if path:
            return path
        for candidate in Ollama.DEFAULT_PATHS:
            if candidate and os.path.isfile(candidate):
                return candidate
        raise RuntimeError(
            "ollama executable not found. Install Ollama from "
            "https://ollama.com/download then re-run this script."
        )

    def list(self) -> set[str]:
        out = subprocess.run([self.cli, "list"], capture_output=True, text=True, check=True).stdout
        return {line.split()[0] for line in out.splitlines()[1:] if line.strip()}

    def has(self, model: str) -> bool:
        return any(m == model or m.startswith(model + ":") for m in self.list())

    def pull(self, model: str) -> None:
        LOG.info("  ollama pull %s", model)
        subprocess.run([self.cli, "pull", model], check=True)

    def create_with_ctx(self, base: str, derived: str, num_ctx: int) -> None:
        LOG.info("  building %s from %s with num_ctx=%d", derived, base, num_ctx)
        with tempfile.NamedTemporaryFile("w", suffix=".Modelfile", delete=False, encoding="ascii") as f:
            f.write(f"FROM {base}\nPARAMETER num_ctx {num_ctx}\n")
            modelfile = f.name
        try:
            subprocess.run([self.cli, "create", derived, "-f", modelfile], check=True)
        finally:
            os.unlink(modelfile)


# ----------------------------------------------------------------- Speaches

class Speaches:
    """OpenAI-compatible TTS+STT service."""

    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")

    def models(self) -> set[str]:
        try:
            payload = _http("GET", f"{self.base}/v1/models", timeout=5)
        except (HttpError, urllib.error.URLError):
            return set()
        return {m["id"] for m in payload.get("data", [])}

    def has(self, model: str) -> bool:
        return model in self.models()

    def download(self, model: str) -> None:
        LOG.info("  speaches download %s", model)
        try:
            _http("POST", f"{self.base}/v1/models/{model}", timeout=900)
        except HttpError as exc:
            if exc.code == 409:           # already present, race condition
                return
            raise


# ------------------------------------------------------------ orchestration

def wait_for(url: str, label: str, timeout: int = 300) -> None:
    LOG.info("  waiting for %s ...", label)
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(url, timeout=3).read()
            return
        except Exception as exc:
            last_error = exc
            time.sleep(2)
    raise TimeoutError(f"{label} not ready at {url} after {timeout}s; last error: {last_error}")


def render_hardware(hw: HardwareInfo) -> str:
    bits = [f"platform={hw.platform}/{hw.arch}", f"RAM={hw.ram_gb} GiB"]
    if hw.nvidia_vram_gb:
        bits.append(f"NVIDIA={hw.nvidia_vram_gb} GiB")
    if hw.apple_silicon:
        bits.append("Apple Silicon (Metal)")
    bits.append(f"budget={hw.budget_gb} GiB")
    bits.append(f"tier={hw.tier}")
    return ", ".join(bits)


def run(settings: Settings) -> None:
    hw = settings.hardware
    LOG.info("Detected hardware: %s", render_hardware(hw))
    LOG.info("Picked chat model: %s (built from %s, num_ctx=%d)",
             settings.chat_model, settings.chat_base, settings.num_ctx)

    LOG.info("\n[1/5] Wait for services")
    wait_for(f"{settings.ollama_url}/api/tags", "host Ollama")
    wait_for(f"{settings.speaches}/v1/models",  "Speaches")
    wait_for(f"{settings.api_base}/api/credentials/status", "Open Notebook")

    LOG.info("\n[2/5] Ollama: pull base + build %d-token-context derived model",
             settings.num_ctx)
    ollama = Ollama()
    if not ollama.has(settings.chat_base):  ollama.pull(settings.chat_base)
    if not ollama.has(settings.embed_model): ollama.pull(settings.embed_model)
    if not ollama.has(settings.chat_model):
        ollama.create_with_ctx(settings.chat_base, settings.chat_model, settings.num_ctx)
    else:
        LOG.info("  %s already present", settings.chat_model)

    LOG.info("\n[3/5] Speaches: ensure Kokoro + faster-whisper present")
    speaches = Speaches(settings.speaches)
    for model in (settings.tts_model, settings.stt_model):
        if speaches.has(model):
            LOG.info("  %s already present", model)
        else:
            speaches.download(model)

    LOG.info("\n[4/5] Open Notebook: register credentials, models and defaults")
    on = OpenNotebook(settings.api_base)
    ollama_cred = on.ensure_credential(
        name="Ollama (host)",
        provider="ollama",
        modalities=("language", "embedding"),
        base_url="http://host.docker.internal:11434",
    )
    speaches_cred = on.ensure_credential(
        name="Speaches (local)",
        provider="openai_compatible",
        modalities=("text_to_speech", "speech_to_text"),
        api_key="sk-not-needed",
        # base_url is what Open Notebook's "test credential" UI checks; the
        # service-specific endpoint_tts / endpoint_stt are what the runtime
        # actually uses.
        base_url="http://host.docker.internal:8969/v1",
        endpoint_tts="http://host.docker.internal:8969/v1",
        endpoint_stt="http://host.docker.internal:8969/v1",
    )

    chat_id  = on.ensure_model(credential_id=ollama_cred,   provider="ollama",
                               name=settings.chat_model,    model_type="language")
    embed_id = on.ensure_model(credential_id=ollama_cred,   provider="ollama",
                               name=settings.embed_model,   model_type="embedding")
    tts_id   = on.ensure_model(credential_id=speaches_cred, provider="openai_compatible",
                               name=settings.tts_model,     model_type="text_to_speech")
    stt_id   = on.ensure_model(credential_id=speaches_cred, provider="openai_compatible",
                               name=settings.stt_model,     model_type="speech_to_text")

    on.set_defaults(
        default_chat_model           = chat_id,
        default_transformation_model = chat_id,
        default_tools_model          = chat_id,
        large_context_model          = chat_id,
        default_embedding_model      = embed_id,
        default_text_to_speech_model = tts_id,
        default_speech_to_text_model = stt_id,
    )
    LOG.info("  defaults set: chat=%s, embed=%s, tts=%s, stt=%s", chat_id, embed_id, tts_id, stt_id)

    LOG.info("\n[5/5] Open Notebook: rewrite the 6 stock podcast profiles")
    for name in ("business_panel", "solo_expert", "tech_experts"):
        try:
            on.update_speaker_profile(name, voice_model_id=tts_id, tts_model_name=settings.tts_model)
            LOG.info("  speaker  %s -> Kokoro", name)
        except Exception as exc:
            LOG.warning("  speaker %s : %s", name, exc)
    for name in ("business_analysis", "solo_expert", "tech_discussion"):
        try:
            on.update_episode_profile(name, chat_model_id=chat_id, chat_model_name=settings.chat_model)
            LOG.info("  episode  %s -> Ollama", name)
        except Exception as exc:
            LOG.warning("  episode %s : %s", name, exc)

    LOG.info(
        "\nAll done. Open http://localhost:8502 - chat, podcasts and voice "
        "are pre-configured."
    )


# ----------------------------------------------------------------- entry point

def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Provision the Open Notebook stack (Ollama + Speaches).",
    )
    parser.add_argument("--api-base",   default="http://localhost:5055",
                        help="Open Notebook REST API URL (default: %(default)s).")
    parser.add_argument("--ollama-url", default="http://localhost:11434",
                        help="Host Ollama URL (default: %(default)s).")
    parser.add_argument("--speaches",   default="http://localhost:8969",
                        help="Speaches URL (default: %(default)s).")
    parser.add_argument("--detect-only", action="store_true",
                        help="Print detected hardware + chosen tier and exit.")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="Enable debug logging.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv if argv is not None else sys.argv[1:])
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(message)s",
    )
    settings = build_settings(args)
    if args.detect_only:
        LOG.info("Hardware : %s", render_hardware(settings.hardware))
        LOG.info("Chat     : %s (from %s, num_ctx=%d)",
                 settings.chat_model, settings.chat_base, settings.num_ctx)
        LOG.info("Embed    : %s", settings.embed_model)
        LOG.info("TTS      : %s", settings.tts_model)
        LOG.info("STT      : %s", settings.stt_model)
        return 0
    try:
        run(settings)
    except Exception as exc:
        LOG.error("seed failed: %s", exc, exc_info=args.verbose)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
