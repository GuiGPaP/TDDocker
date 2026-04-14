# Contributing to TDDocker

Thanks for your interest in contributing.

## Development setup

```bash
git clone --recursive https://github.com/GuiGPaP/TDDocker.git
cd TDDocker
uv sync
```

`--recursive` is required to pull in the `sllidar_ros2` submodule used by
`TD_SLlidar_docker/`.

## Running tests

```bash
uv run pytest              # unit tests (~106 tests)
uv run ruff check python/  # lint
uv run pyright python/     # type check
```

## Commit style

Prefix commits with a conventional type scoped to the subsystem:
`feat(TDDocker):`, `fix(TDDocker):`, `docs(SLlidar):`, etc.

## Scope

TDDocker is the Docker lifecycle manager for TouchDesigner. Submit PRs for:
- Transport layer (OSC, WebSocket, NDI, Spout) improvements
- Docker Compose overlay generation and security validation
- TouchDesigner COMP integration and UI
- Cross-platform support (Windows, macOS, Linux)

Out of scope: TD project assets unrelated to container orchestration.

## Reporting issues

Open an issue with: TD version, Docker Desktop version, OS, minimal `compose.yml`
reproducing the problem, and the relevant `td-overlay.yml` excerpt (sanitized).
