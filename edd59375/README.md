# .NET UPLIFTER
**Modernize Legacy .NET. Preserve What Matters.**

A developer-first workbench that scans legacy .NET projects, assesses migration risk, builds a migration plan,
performs *supported* deterministic conversions, validates them with the real .NET SDK, and produces reviewable
artifacts (diff, reports, logs) behind a human approval gate.

## Architecture
Browser UI (`src/dotnet_migrator/static/app.js`, no build step) → FastAPI REST API → SQLAlchemy database (SQLite locally)
← Worker process (leases runs from a durable queue) → .NET SDK (`dotnet restore/build/test`) → artifact store on disk.

## Stack
Python 3.12, FastAPI, SQLAlchemy, Alembic, Pydantic, uvicorn, pytest, ruff; vanilla JS + CSS front end; .NET SDK.

## Prerequisites
Windows + PowerShell, the bundled `.tools\uv`, and a .NET SDK. Target SDKs must be installed to run the build gates
(net10.0 needs the .NET 10 SDK: `winget install Microsoft.DotNet.SDK.10`).

## Run
```powershell
.\start-demo.ps1        # init DB, start worker + API, open http://localhost:8000/
```
Manual (three terminals, from the project folder):
```powershell
$env:UV_PROJECT_ENVIRONMENT=".venv-local"; .\.tools\uv\uv.exe sync --extra dev --python 3.12   # once
$env:DATABASE_URL="sqlite:///./var/dev.db"
.\.venv-local\Scripts\dotnet-migrator.exe init-db
.\.venv-local\Scripts\dotnet-migrator.exe serve --port 8000
.\.venv-local\Scripts\dotnet-migrator.exe worker
.\.venv-local\Scripts\dotnet-migrator.exe assess examples\LegacyAspNetMvc
```

## Test
```powershell
.\.venv-local\Scripts\python.exe -m pytest
.\.venv-local\Scripts\ruff.exe check src tests alembic
```

## Demo
Scenario A: zip `examples\Net8ClassLibrary` → New Migration → pick target → run → review diff → approve → download artifacts.
Scenario B: zip `examples\LegacyAspNetMvc` → import → see assessment + blockers; the run stops at the specialist boundary.

## Supported / unsupported
* **Automated:** class libraries and console apps → modern .NET (rules + restore/build/test gates).
* **Assessment and plan only (never claimed as migrated):** ASP.NET MVC / Web API, Web Forms, WCF, Windows Services, WinForms, WPF, Xamarin, Blazor, Razor Pages.
* Legacy `packages.config` projects need the NuGet CLI + .NET Framework reference assemblies to pass the baseline gate; otherwise the run is blocked by design.

## Security
Local mode is **not** a sandbox: only run authorized projects. SQL inspection is read-only and credentials come from an
environment variable. External AI providers are off by default; code is never sent automatically. Original sources are
never modified (conversion happens on a copy). Human approval is required for every run.

## Known limitations
No Docker or live SQL Server verification yet; the SQL screen has a clearly labelled SAMPLE dataset. net10.0 build gates need the .NET 10 SDK installed.
No multi-user login UI yet (API-key support exists in the backend).

## Roadmap
Container sandbox for workers, more conversion rules (Web API), EF6 → EF Core assistant, optional AI provider adapters, team/SaaS edition.
