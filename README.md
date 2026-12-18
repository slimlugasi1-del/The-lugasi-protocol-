# ForgeHub

Neon-green, Hugging Face–inspired model discovery dashboard.

## Run locally

The dashboard and routing API are served together by the Python standard-library server. Set your OpenRouter key in the server environment (never in browser code):

```bash
export OPENROUTER_API_KEY="your-key"
export OPENROUTER_MODEL="openai/gpt-4o-mini" # optional
python3 server.py
```

Visit `http://127.0.0.1:4173`. The server binds to loopback by default. SQLite data is stored in `dowe.db`; set `DOWE_DB` to choose another path.

## Connect the published app to OpenRouter

GitHub Pages hosts only the static website; it cannot run the Python API or safely store an OpenRouter key. To use live routing, deploy this repository as a web service using the included `render.yaml`:

1. In Render, choose **New → Blueprint**, connect this GitHub repository, and deploy the blueprint.
2. When prompted, enter your OpenRouter key for `OPENROUTER_API_KEY` in Render's environment settings. Do not add it to GitHub files, Pages settings, or browser code.
3. Open the deployed Render URL. The page and Python API are served together there; confirm `/api/health` reports `cloud_configured: true`.

The GitHub Pages site remains a static preview and cannot make authenticated OpenRouter requests by itself. Render's free service may sleep when idle, and its local SQLite history is not durable across service restarts.

To enable local inference, configure an OpenAI-compatible endpoint and its model before starting the server:

```bash
export DOWE_LOCAL_BASE_URL="http://127.0.0.1:11434/v1"
export DOWE_LOCAL_MODEL="your-local-model"
```

An optional `DOWE_LOCAL_API_KEY` is sent to the local endpoint. When local inference is configured, fitting requests stay local; otherwise requests route to OpenRouter when available.

## Included

- Live public model metadata from the Hugging Face Hub API
- Live catalog stats for the current results; sample fallback models are labeled and excluded from the stats
- Search, model filters, model detail dialogs, and model-card links
- Model-to-runtime deployment-review handoff; the selected Hugging Face weights are not downloaded or executed
- SQLite-backed model profiles and route history
- Memory/workload-aware local, OpenRouter, or defer routing
- Dashboard prompt runner, provider status, and simulated offline routing
- Agent workflow cards
- Training/customization workspace UI
- Local fallback models when the API is unavailable

Route memory values are sample estimates for the seeded profiles, not hardware benchmarks. Prompts are not stored in route history, but cloud-routed prompts are sent to OpenRouter. The training and agent controls remain front-end previews.

## API

- `GET /api/health` — runtime and provider configuration status
- `GET /api/models` — persisted model profiles
- `GET /api/history` — recent routing decisions (no prompt text)
- `POST /api/route` — choose local, cloud, or defer for a memory/workload profile
- `POST /api/chat` — route and execute a prompt through the configured provider

Run the backend tests with `python3 -m unittest discover -s tests -v` and the dashboard test with `node --test tests/runtime_ui.test.js`.
