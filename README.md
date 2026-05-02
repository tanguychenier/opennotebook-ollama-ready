# Open Notebook + Ollama - turn-key stack

[![Docker](https://img.shields.io/badge/Docker-required-2496ED.svg)](https://www.docker.com/) [![Ollama](https://img.shields.io/badge/Ollama-host-000000.svg)](https://ollama.com/) [![Open Notebook](https://img.shields.io/badge/App-Open%20Notebook-blueviolet.svg)](https://www.open-notebook.ai/) [![Cross-platform](https://img.shields.io/badge/OS-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)](#supported-platforms) [![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

> A **turn-key Docker stack** that runs [Open Notebook](https://www.open-notebook.ai/) (the open-source NotebookLM alternative) entirely on your machine - **chat**, **embeddings**, **text-to-speech** and **speech-to-text** - with no paid API key required.
>
> Clone, run one script, and the app is ready to use: provider registered, models pulled, defaults set, podcast profiles rewritten. **No clicks in Settings, no manual wiring.** The installer detects your hardware (RAM, NVIDIA VRAM, Apple Silicon) and picks a chat model that fits.

## What you get

| Capability | Service | Notes |
| --- | --- | --- |
| **Chat / Embeddings** | [Ollama](https://ollama.com/) on the host | Runs on your host (not in Docker), so it uses your GPU directly. The seed script picks `llama3.2:1b`, `llama3.2:3b` or `llama3.1:8b` based on the memory it can use, and rebuilds it with a smaller context window when needed. |
| **TTS (text-to-speech)** | [Speaches](https://github.com/speaches-ai/speaches) + [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) | OpenAI-compatible container. ~300 MB model, multilingual, good quality. |
| **STT (speech-to-text)** | Speaches + [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Whisper-small (~480 MB). |
| **Database** | [SurrealDB](https://surrealdb.com/) | Notes, sources, vector store. |

## Supported platforms

| Platform | Tested | Notes |
| --- | --- | --- |
| **Windows 10/11** | yes | Docker Desktop + Ollama desktop app + PowerShell 5+ |
| **macOS (Intel & Apple Silicon)** | yes | Docker Desktop + Ollama desktop app or `brew install ollama` |
| **Linux** | yes | Docker Engine + Compose v2 + `ollama serve` |

The installer auto-detects:

- system RAM,
- NVIDIA VRAM (via `nvidia-smi`),
- Apple Silicon unified memory (via `sysctl`),

and picks a model tier:

| Tier | Memory budget | Default chat model | Why |
| --- | --- | --- | --- |
| `small` | < 5 GiB | `llama3.2:1b-4k` | Fast, fits anywhere |
| `medium` | 5-10 GiB | `llama3.2:3b-4k` | Balanced |
| `large` | 10-16 GiB | `llama3.1:8b-8k` | Quality + headroom |
| `xlarge` | >= 16 GiB | `llama3.1:8b-16k` | Long-context |

You can override every default with environment variables (see [Configuration](#configuration)).

## Requirements

- **Docker Desktop** (Windows/macOS) or **Docker Engine + Compose v2** (Linux)
- **[Ollama](https://ollama.com/download)** installed on the host (not inside Docker)
- **Python 3.8+** (already on macOS and most Linux distros; on Windows install from [python.org](https://www.python.org/downloads/))
- ~5 GB of free disk for images, plus the Ollama model (1 to 5 GB)
- 8 GB RAM minimum, 16 GB recommended; a discrete GPU makes chat noticeably faster

## Quick start

### Windows (PowerShell)

```powershell
git clone https://github.com/Tan-Software/opennotebook-ollama-ready.git
cd opennotebook-ollama-ready
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

### macOS / Linux

```sh
git clone https://github.com/Tan-Software/opennotebook-ollama-ready.git
cd opennotebook-ollama-ready
chmod +x scripts/start.sh
./scripts/start.sh
```

The `start` script:

1. resolves a Python interpreter,
2. generates `.env` with a fresh encryption key,
3. starts the host Ollama if it is not already running,
4. brings up the 3 containers (`docker compose up -d`),
5. invokes `scripts/seed.py`, which detects the hardware tier, pulls and builds the chat model on Ollama, downloads Kokoro + Whisper into Speaches, registers credentials and models in Open Notebook, sets every default model slot, and rewrites the 6 stock podcast profiles to use Ollama + Kokoro instead of OpenAI.

After 1 to 5 minutes (mostly bandwidth):

```text
Open Notebook is ready at http://localhost:8502
```

Open the UI and start chatting. **No buttons to click in Settings.**

## Verify it works

```sh
docker compose ps          # all three services 'running'
ollama list                # llama3.2:3b-4k (or whichever tier you got) + nomic-embed-text
```

In the UI (<http://localhost:8502>) the **Modèles** menu should show every dropdown filled in (chat, embedding, transformation, tools, large context, TTS, STT) and no "Required models missing" banner. The **Podcasts** menu should be free of "Configuration required" warnings.

## Configuration

`.env` (created by `start`):

| Variable | Default | Purpose |
| --- | --- | --- |
| `OPEN_NOTEBOOK_ENCRYPTION_KEY` | (generated) | Encrypts credentials in SurrealDB. **Do not change once set.** |
| `SURREAL_USER`, `SURREAL_PASSWORD` | `root` / `root` | Internal SurrealDB credentials |
| `OPEN_NOTEBOOK_UI_PORT` | `8502` | Web UI port |
| `OPEN_NOTEBOOK_API_PORT` | `5055` | REST API port |
| `SPEACHES_PORT` | `8969` | Speaches port |
| `OLLAMA_BASE_URL` | `http://host.docker.internal:11434` | Ollama URL as seen from the Open Notebook container |
| `OPEN_NOTEBOOK_EMBEDDING_BATCH_SIZE` | `16` | Lower it (e.g. `4`) on slow CPUs |

`scripts/seed.py` flags / environment overrides:

| Variable | Default | Purpose |
| --- | --- | --- |
| `OPEN_NOTEBOOK_API_URL` | `http://localhost:5055` | API endpoint |
| `OLLAMA_BASE_URL_HOST` | `http://localhost:11434` | Host Ollama URL (as seen from the host) |
| `SPEACHES_HOST` | `http://localhost:8969` | Speaches URL |
| `CHAT_BASE_MODEL` | tier-dependent | Base model pulled on Ollama |
| `CHAT_MODEL` | tier-dependent | Derived model name registered in Open Notebook |
| `CHAT_NUM_CTX` | tier-dependent | Context window for the derived model |
| `EMBED_MODEL` | `nomic-embed-text` | Embedding model |
| `TTS_MODEL` | `speaches-ai/Kokoro-82M-v1.0-ONNX` | TTS model |
| `STT_MODEL` | `Systran/faster-whisper-small` | STT model |

Print the detected tier without running the install:

```sh
python3 scripts/seed.py --detect-only
```

Force a different model:

```sh
CHAT_BASE_MODEL=qwen2.5:7b CHAT_MODEL=qwen2.5:7b-8k CHAT_NUM_CTX=8192 \
  python3 scripts/seed.py
```

## Project layout

```text
opennotebook-ollama-ready/
├── docker-compose.yml      # surrealdb + speaches + open_notebook
├── .env.example
├── .gitignore
├── LICENSE
├── README.md
├── scripts/
│   ├── seed.py             # cross-platform installer (provisions Open Notebook)
│   ├── start.ps1           # Windows entry point
│   └── start.sh            # macOS / Linux entry point
└── data/                   # gitignored, persisted state
    ├── surrealdb/
    └── open_notebook/
```

## Useful commands

```sh
# Status
docker compose ps
docker compose logs -f open_notebook

# Re-run the installer (idempotent: skips work that's already done)
python3 scripts/seed.py            # macOS / Linux
python scripts\seed.py             # Windows

# Ollama models on the host
ollama list
ollama pull <model>
ollama rm <model>

# Stop (data preserved)
docker compose down

# Wipe everything (notes included)
docker compose down -v
rm -rf data/
```

## Troubleshooting

| Symptom | Cause / Fix |
| --- | --- |
| `OPEN_NOTEBOOK_ENCRYPTION_KEY must be set` | `.env` missing. Run the start script, which generates it. |
| Chat returns "AI provider is temporarily unavailable" | Ollama tried to load a model that doesn't fit in available memory. Re-run `seed.py` so all model slots point at the auto-picked model. |
| `model requires more system memory (X GiB) than is available (Y GiB)` | Lower `CHAT_NUM_CTX` (e.g. `2048`) or pick a smaller tier (`CHAT_BASE_MODEL=llama3.2:1b`). |
| `port is already allocated` | 8502, 5055 or 8969 already in use. Change them in `.env`. |
| "Configuration required" banner on Podcasts | The seed didn't finish or you have manually edited the profiles. Re-run `seed.py`. |
| Ollama doesn't auto-start | `ollama serve &` (Linux), or open the Ollama app (Windows/macOS). |
| Apple Silicon: tier picked is too small | Apple unified memory is shared with the GPU; the script budgets 60% of RAM. Override with `CHAT_BASE_MODEL=llama3.1:8b CHAT_MODEL=llama3.1:8b-8k CHAT_NUM_CTX=8192`. |

## Security

- Port 8502 is **not authenticated** - do not expose it to the internet without a reverse proxy + auth (Caddy + basic-auth, Authelia, etc.).
- `OPEN_NOTEBOOK_ENCRYPTION_KEY` encrypts third-party API keys you might add later. If you stay 100 % local, no sensitive credential is stored.
- `data/` holds all your notes in plaintext. Back it up regularly.

## References

- Open Notebook: <https://github.com/lfnovo/open-notebook> · <https://www.open-notebook.ai/>
- Ollama models: <https://ollama.com/library>
- Speaches: <https://github.com/speaches-ai/speaches>
- Kokoro TTS: <https://huggingface.co/hexgrad/Kokoro-82M>
- SurrealDB: <https://surrealdb.com/>

## License

MIT - see [`LICENSE`](LICENSE). Open Notebook, Ollama, Speaches, Kokoro, faster-whisper and SurrealDB keep their own licenses.

## Author

This project is built and maintained by [**Tansoftware**](https://www.tansoftware.com) - **Tanguy Chénier**.

- Company website: [tansoftware.com](https://www.tansoftware.com)
- LinkedIn: [linkedin.com/in/tanguy-chenier](https://www.linkedin.com/in/tanguy-chenier/)
- GitHub organization (where this repo lives): [@Tan-Software](https://github.com/Tan-Software)

### More open-source tools by the same author

Latest shared tools are published on the personal account: **[github.com/tanguychenier](https://github.com/tanguychenier)**.

A few recent repositories from there:

- [Terminal_3DEngine](https://github.com/tanguychenier/Terminal_3DEngine) - a 3D cube renderer that prints to the terminal, written in PHP from scratch.
- [Cryptanalyse](https://github.com/tanguychenier/Cryptanalyse) - Python utilities for cryptanalysis challenges (Root-Me information-security exercises).

For the up-to-date list, visit [github.com/tanguychenier](https://github.com/tanguychenier).
