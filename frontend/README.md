# AI Data Engineer Studio (frontend)

React 18 + TypeScript + Vite + Tailwind, served by FastAPI at `/studio/`.

## Workspaces

| Route | What it does |
|---|---|
| `/studio/` | Dataset health, latest cleaning run, latest queued job |
| `/studio/datasets` | Upload, inspect and clear the active dataset |
| `/studio/cleaner` | Validate a file, read the findings, approve or roll back corrections |
| `/studio/jobs` | Queue read-only scans of files too large for one request |
| `/studio/analyst` | Ask questions; answers with KPIs and ECharts figures |
| `/studio/architect` | Data contract, pipeline, storage, security, cost, Mermaid diagram |
| `/studio/reports` | Download the latest analysis and architecture Markdown |

Light and dark themes, a command palette (Ctrl/Cmd K), keyboard-accessible
controls, and a layout that works down to phone width.

## Develop

```bash
# terminal 1, repo root
uvicorn app:app --reload
# terminal 2
cd frontend && npm install && npm run dev      # http://localhost:5173/studio/
```

`VITE_BACKEND_ORIGIN` overrides the dev proxy target (default `http://localhost:8000`).

## Build

```bash
npm run build          # type-checks, then writes frontend/dist (served by FastAPI)
```

## Design notes

- **The trust ledger** shows *Integrity*, *Execution* and *Business quality* as
  three separate claims, mirroring `engineer_runtime/cleaning_contract.py`.
  Business quality stays "Not assessed" until a validated business contract
  exists, and a validated-but-unchanged run is never called "cleaned".
- **Deferred work looks deferred.** Held suggestions, impact estimates and
  approval controls are labelled as counts and candidates, never as results.
- **Approval scope is stated in the UI.** When no accounts are configured the
  sidebar says the session is a local workspace; with `CLEANER_AUTH_ACCOUNTS`
  set it shows the account and whether it may approve.
- **Chart options are revived safely.** The backend sends two formatter
  callbacks as `{"function": "..."}` strings; `components/charts/EChart.tsx`
  maps them to local implementations and never evaluates them.
- **Untrusted content stays inert.** Markdown renders without raw HTML and
  Mermaid runs with `securityLevel: "strict"`.
- Server file paths never reach the browser; the API strips them.
