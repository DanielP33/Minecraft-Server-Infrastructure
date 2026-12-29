<div align="center">
  <img src="assets/server-hero.svg" width="100%" alt="Minecraft Server Infrastructure — vanilla, Forge, persistent worlds, backups and recovery">
</div>

# Minecraft Server Infrastructure

**A self-hosted Java Edition server lab built around Docker Compose, persistent worlds and repeatable recovery.** Run Vanilla or Forge independently, customize the resources, manage your server from a terminal and recover a world from a backup without overwriting the original.

| Profile | Minecraft | Java | Default local port |
| --- | --- | --- | --- |
| Vanilla | 1.21.11 | 21 | 25565 |
| Forge | 1.20.1 (Forge 47.4.32) | 17 | 25566 |

[Quick start](#quick-start) · [Architecture](#architecture) · [Forge](#forge-mods) · [Backups & recovery](#backup-and-recovery)

## Architecture

```mermaid
flowchart LR
    Client["Java Edition client"] -->|"Game TCP port"| MC["Minecraft server"]
    Operator["Operator · mcctl"] -->|"Container console / RCON"| MC
    MC -->|"read/write"| World[("Persistent world + configuration")]
    Backup["Scheduled backup service"] -->|"Save coordination · private RCON"| MC
    World -->|"read-only access"| Backup
    Backup --> Archives[("Private backup archives")]
    Archives -->|"Restore into new instance"| Recovered[("Independent recovered world")]
```

Each named instance gets its own Compose project, state directory, RCON secret and backup rotation. The game port binds to the host loopback address by default; RCON is accessible inside the private Compose network only. The backup service coordinates saves with the server and writes compressed archives to a separate private host directory.

## Quick start

Requirements: Linux or WSL 2, Docker Engine/Desktop with Compose v2, Python 3.10+ and an account with Docker access (run as a non-root user). Allow at least 3–4 GiB available RAM per server, plus disk space for the world and backups.

```bash
git clone https://github.com/DanielP33/Minecraft-Server-Infrastructure.git
cd Minecraft-Server-Infrastructure
python3 scripts/mcctl.py vanilla init --mode vanilla

# Read the Minecraft EULA, then edit state/vanilla/.env
# Set EULA=TRUE only if you agree.
python3 scripts/mcctl.py vanilla up
python3 scripts/mcctl.py vanilla status
```

Connect from a matching Java Edition client to `127.0.0.1:25565`. The whitelist starts enabled, so add your Minecraft profile through the console:

```bash
python3 scripts/mcctl.py vanilla console
```

Run `whitelist add YourMinecraftName` in the server console. Exit the RCON CLI with Ctrl+C. To access the server from another machine, deliberately change `BIND_IP` in the instance's `.env` to an appropriate LAN IP, configure your host firewall, and recreate the stack through `up`. For remote access, prefer a private VPN. No router or firewall configuration is changed automatically.

## Forge mods

```bash
python3 scripts/mcctl.py forge init --mode forge
# Put compatible, trusted Forge 1.20.1 mod JARs in state/forge/mods/
# Review state/forge/.env and set EULA=TRUE if you agree.
python3 scripts/mcctl.py forge up
```

The Forge instance uses its own data, backup directory and port. The mod folder is mounted read-only and the upstream server image copies the mod files into its writable server data area. Use matching client mods where required. No mods, game JARs or installers are distributed in this repository. For an exact older modpack, its Java, Minecraft and Forge versions must be selected together; never open an old world in an incompatible version.

## Day-to-day operations

| Command | Purpose |
| --- | --- |
| `python3 scripts/mcctl.py vanilla status` | Check server health and backup container status |
| `python3 scripts/mcctl.py vanilla logs` | Follow recent service logs |
| `python3 scripts/mcctl.py vanilla console` | Manage the live game via its local RCON console |
| `python3 scripts/mcctl.py vanilla backup` | Start a coordinated on-demand backup |
| `python3 scripts/mcctl.py vanilla down` | Gracefully stop the stack, keeping host data |

Change resource limits, maximum players, view distance and backup retention in the instance's `.env`. Keep the container memory limit above the Java heap to account for native memory and other processes. The images and game versions are pinned; review [operations](docs/operations.md) before upgrading.

## Backup and recovery

Backups run every six hours by default, with 14 days of retention, and can also be started on demand. The backup service pauses automatic saving, flushes saved game data, archives it and resumes saving through private RCON. Vanilla backups omit downloaded JARs. Forge backups include the installed runtime libraries and mod files because the installer metadata depends on them. Both include server properties, configuration, world data and player state; keep your original mod folder separately as well. Never distribute backup archives.

Restore to a **new instance**, never over a running server:

```bash
python3 scripts/mcctl.py vanilla backup
# Choose the exact completed .tar.gz from state/vanilla/backups/.
python3 scripts/mcctl.py recovered init --mode vanilla --restore "state/vanilla/backups/REPLACE-WITH-BACKUP-NAME.tar.gz"

# Review state/recovered/.env: choose a different PORT (e.g. 25567)
# and review the same Minecraft version, set EULA=TRUE if accepted.
python3 scripts/mcctl.py recovered up
python3 scripts/mcctl.py recovered status
```

The restore tool rejects unsafe archive paths, links, missing world files and an already-existing target. It creates a fresh RCON secret and keeps the original instance intact. Backups are private because they contain game state and configuration; copy them to separate storage for real disaster recovery. See [the full recovery guide](docs/operations.md#recovery).

## Project history

Built from two early Minecraft Docker projects: [Vanilla 1.8.9 and Forge 1.12.2](legacy/README.md). Their original configuration snapshots are preserved for learning; the current deployment is independently configured and authenticated.

This is an independent infrastructure project, not an official Minecraft product. It uses [itzg/minecraft-server](https://github.com/itzg/docker-minecraft-server) and [itzg/mc-backup](https://github.com/itzg/docker-mc-backup). Read the [Minecraft EULA](https://www.minecraft.net/en-us/eula) before launching a server.

