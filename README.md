# AI Software Factory (OpenCode edition)

A team of AI agents that build software together, on one machine:

- [Scion](https://github.com/GoogleCloudPlatform/scion) runs the agents in containers.
  The Hub, its hosted Runtime Broker and the web UI run locally (`scion server start`).
- [OpenCode](https://opencode.ai) is the coding agent in each container
  (`harness-configs/asf-opencode`, built on Scion's own OpenCode harness).
- The MLflow AI Gateway is the model router: agents ask for `small`, `medium` or
  `large`; MLflow forwards to the provider you configure and records traces.
- [Kata](https://github.com/kenn-io/kata) is the agents' shared task tracker.

Project overview and developer documentation: [docs/project.md](docs/project.md).

## Quick start

Linux and macOS:

```bash
git clone --recurse-submodules <this repo> && cd <repo>
make prepare   # optional, ahead of time: downloads images and Scion, needs no secrets
make setup
```

`make prepare` fetches everything setup needs except your credentials: the Python
environment, the Docker images and the Scion binary (see
[before the workshop](docs/setup-steps.md#before-the-workshop-make-prepare)). Run it the
day before; `make setup` then only asks for the model provider key and the GitHub token.

Windows (PowerShell; runs everything inside WSL2, see
[platforms](docs/setup-steps.md#platforms)):

```powershell
.\setup.ps1
```

You need Docker (Compose v2 >= 2.24), git, make and curl. `make setup` takes care
of the rest without sudo: it uses Python 3.10+ when your machine has it, and otherwise
downloads it into `.toolchain/` in this checkout. Scion and the agent images come
prebuilt from this repository's CI ([prebuilt artifacts](docs/setup-steps.md#prebuilt-images-and-scion-binary));
only when they cannot be fetched does setup build them, with Go and Node.js from your
machine or downloaded into `.toolchain/` (see
[setup steps](docs/setup-steps.md#go-and-nodejs-for-the-scion-build)).
On Linux it also adds Docker's buildx plugin to `~/.docker/cli-plugins` when your
Docker install lacks it.
On Windows everything runs in the WSL2 distribution, and the checkout must be in
the WSL filesystem.

Setup walks you through everything and can be run again at any time; finished
steps are skipped:

1. Prerequisites and configuration: `.env`, `.env.secrets`, your identity, and the
   **model provider** MLflow routes to, with its API key (the only credential setup
   needs). The default is OpenRouter: get a key at https://openrouter.ai/keys, or
   pick another provider (see [model provider](docs/setup-steps.md#model-provider)).
2. Services: MLflow, Kata and telemetry in Docker Compose, then one small test
   call to each of the `small`/`medium`/`large` endpoints.
3. Scion: installs the `scion` command (CLI, Hub and web UI), downloaded prebuilt
   for the `scion/` submodule's commit, or built from it when there is none.
4. Agent images: pulls `asf-opencode` (or the tool variant you chose) from
   `ghcr.io/isakholmdahl`, or builds the Scion base image, `asf-opencode` and its
   tool variants (pnpm, Python) when the pull fails.
5. Start: writes `~/.scion/settings.yaml` and starts the local Hub and broker.
6. Publish: optional GitHub PAT for the agents, roles (templates), skills, harness
   configs and Hub settings.
7. A final check (`make doctor`).

When it finishes:

| | |
|---|---|
| Scion web UI | http://localhost:8080 |
| [Kata (tasks and handoffs)](docs/setup-steps.md#shared-task-tracker) | http://127.0.0.1:7777 |
| MLflow (endpoints, traces) | http://localhost:5001 |
| Grafana (agent telemetry) | http://localhost:3000 |

## Start working

In a git repository you want the agents to work on:

```bash
scion start my-task --type coordinator "Add a health endpoint and tests"
scion list
scion attach my-task          # the agent's OpenCode session (detach: tmux prefix + d)
```

or start and talk to a coordinator in the web UI. Roles and how they cooperate:
[docs/agent-roles.md](docs/agent-roles.md).

## Everyday commands

```bash
make help                 # all commands
make doctor               # check the installation; every problem comes with a fix
make doctor-fix           # also apply the safe automatic repairs
make start                # start or update the services, Hub and broker
make setup-services       # after changing the provider, models or key
make setup-images         # pull (or rebuild) the agent images
make setup SETUP_ARGS="--build-images --build-scion"   # build locally, no prebuilt artifacts
make setup-publish        # republish roles, skills and Hub settings
make cleanup              # remove what setup created (data volumes only when ticked)
scion server status|stop|start
```

## Configuration

| File | Holds |
|---|---|
| `asf.yaml` | Committed defaults: model provider and endpoint models, ports, default harness, prebuilt artifacts |
| `asf.local.yaml` | Your overrides, same structure (gitignored) |
| `.env.secrets` | `MODEL_PROVIDER_API_KEY`, Kata token, your identity (gitignored) |
| `.env` | Generated from `asf.yaml` for Docker Compose |

Example `asf.local.yaml`:

```yaml
mlflow:
  provider: openai
  endpoints:
    small: gpt-5.5-mini
    medium: gpt-5.5
    large: gpt-5.5
```

Details: [docs/project.md](docs/project.md#configuration).

## Documentation

- [docs/project.md](docs/project.md): what the parts are and where to change what
- [docs/setup-steps.md](docs/setup-steps.md): platforms, model provider, setup steps, cleanup
- [docs/opencode-harness.md](docs/opencode-harness.md): how an agent starts and is configured
- [docs/scion-primer.md](docs/scion-primer.md): the Scion concepts this project relies on
- [docs/templates-and-skills.md](docs/templates-and-skills.md), [docs/agent-roles.md](docs/agent-roles.md): roles and skills
- [TELEMETRY.md](TELEMETRY.md): metrics and dashboards
