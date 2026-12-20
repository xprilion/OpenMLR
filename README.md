<p align="center"><img src="assets/logo-200.png" alt="OpenMLR" width="120" /></p>
<h1 align="center">OpenMLR</h1>
<p align="center">A local-first ML research agent: review evidence, run experiments, and write a complete paper in one workspace.</p>

[MIT License](LICENSE) · [Documentation](https://openmlr.dev)

## The research workspace

Four views cover the workflow: **Research**, **Paper**, **Files**, and **Terminal**.
The conversation is the control surface; tasks, sources, code and manuscripts persist in the project.

- **Sources:** arXiv, OpenAlex, Semantic Scholar and CrossRef; GitHub and Hugging Face; web search and connected MCP servers.
- **Experiments:** run code on configured local or remote compute, track metrics and checkpoints, generate figures, compare ablations and audit reproducibility through agent tools.
- **Papers:** write and revise one section at a time, check missing sections and citation keys, edit the saved manuscript, and export Markdown, LaTeX and BibTeX.
- **Local models:** Ollama, LM Studio and custom OpenAI-compatible servers. Cloud providers remain optional. Helper calls inherit the selected provider.
- **Small contexts:** a short research prompt, a focused tool catalog, tools loaded on demand, and compaction that reserves space for the response.

The Paper view uses the same saved manuscript as the agent. It starts empty; there are no demo findings or canned AI revisions. Manuscript checks establish structural and citation consistency. Researchers must verify scientific claims against sources and real experiment logs. PDF compilation requires an installed LaTeX engine and only reports success when a PDF was produced. The agent can compile a saved `.tex` file directly, preserving relative figure paths and bibliography files without loading the full manuscript into model context. Generated PDFs have a locally bundled, on-demand PDF.js viewer with page navigation and zoom.

## Quick start: one container

```bash
git clone https://github.com/xprilion/OpenMLR.git
cd OpenMLR
docker compose -f docker-compose.local.yml up --build -d
```

Open `http://localhost:3000`, create an account, and connect a provider.
This configuration uses SQLite and persisted volumes for data, workspaces and keys.

For Ollama or LM Studio running on the host, use the server URL accessible from the container:

| Provider | Docker URL | Native URL |
|---|---|---|
| Ollama | `http://host.docker.internal:11434/v1` | `http://localhost:11434/v1` |
| LM Studio | `http://host.docker.internal:1234/v1` | `http://localhost:1234/v1` |

Load a model in your server, then choose its actual ID in the model picker.
In **Settings → Agent**, set **Context window** to the server's configured capacity;
0 uses a conservative default (4,096 tokens for local/custom models). This setting does not change the server itself.
Start with short queries and draft individual sections. See [Ollama context configuration](https://docs.ollama.com/context-length) and [LM Studio tool use](https://lmstudio.ai/docs/developer/openai-compat/tools). The selected model must support tool calling.

The optional `.env` file can supply a stable `JWT_SECRET_KEY`; without one, sign-in sessions reset when the server restarts. Research data persists.

## Native service

With the backend dependencies installed and the frontend built, run the app directly on the host to use local model servers and the installed LaTeX engine:

```bash
OPENMLR_BIND_ADDRESS=0.0.0.0 bash scripts/serve-local.sh
```

The default bind address is `127.0.0.1`; `0.0.0.0` enables LAN access on port 3000. Set `JWT_SECRET_KEY` in `.env` for stable sign-in sessions. For a persistent deployment, also set `ENVIRONMENT=production`, `DATABASE_URL` and `OPENMLR_WORKSPACES_PATH` to durable locations.

The macOS deployment on `mini` runs through the `com.openmlr.web` launch agent. It starts at login and restarts after interruption. Restart it after updating the source or production bundle:

```bash
launchctl kickstart -k "gui/$(id -u)/com.openmlr.web"
```

Logs are in `data/service.stdout.log` and `data/service.stderr.log`. On this host, Tailscale Serve routes `http://mini` to port 3000; LAN access is `http://mini.local:3000`.

## Larger deployments

The existing PostgreSQL + Redis + Celery deployment remains available:

```bash
docker compose -f docker-compose.prod.yml up --build -d
```

Use this when you need durable background jobs. Local in-process turns continue while the server is running, but do not survive a server restart. A `DATABASE_URL` pointing to PostgreSQL preserves the existing database deployment; the default native database is SQLite in `data/openmlr.db`. Existing PostgreSQL data is not automatically copied into SQLite.

## Development

Use Python 3.12+ and Node.js 22.13+ (the same Node major used in CI and the frontend Docker build).

```bash
uv sync --project backend
pnpm install --frozen-lockfile --ignore-scripts
# Terminal 1: no database or queue service needed
DEV_MODE=true uv run --project backend uvicorn openmlr.app:app --app-dir backend --reload --port 3000
# Terminal 2
pnpm --dir frontend dev
```

Open the UI at `http://localhost:5173`; API docs are at `http://localhost:3000/docs`.
`make dev-up` remains available for the full Docker development stack.

## Verification

```bash
make test
make lint
pnpm --dir frontend build
```

## Structure

```text
backend/    FastAPI API, one agent loop, source/compute/writing tools, SQLite or PostgreSQL
frontend/   React research conversation, persisted manuscript, editor and terminal
site/       VitePress documentation
```

Specialized tools remain discoverable through `tool_catalog`; their separate studio interfaces have been removed. LiteLLM-compatible endpoints use the existing HTTP client and do not require the LiteLLM package.

## Contributing

Create a branch, make the change, run the relevant checks, and submit a pull request.
