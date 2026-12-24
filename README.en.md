[🇧🇷 Português](README.md) · 🇺🇸 English

# Pomar Activity Monitor

Processes and system usage in CPU, Memory, Energy, Disk and Network tabs, with a graph and an inspector.

Part of **[Pomar OS](https://github.com/Pomar-OS/pomar-os)**, which brings the Mac way of working to any computer running Ubuntu 24.04, especially old Macs. Development happens in `pomar-os`; this repository is a copy synced on every release, for anyone who wants to study or reuse just this program. The interface is in Brazilian Portuguese (in Pomar OS this app is called **Monitor de Atividade**).

![Activity Monitor](https://raw.githubusercontent.com/Pomar-OS/pomar-os/main/docs/imagens/monitor-de-atividade.webp)

## What it does

- Each tab has its own columns and a bottom panel with a graph (color-coded Memory Pressure)
- Filters: All, Hierarchically, My, System, Active and Windowed processes
- Inspector (⌘I): memory, open files, command line and environment
- Quit and Force Quit (⌥⌘Q) with confirmation; the process is checked first so the wrong PID is never hit
- Lightweight: about 3.6% of one core when open and 0.45% when minimized

## Shortcuts

| Shortcut | What it does |
|---|---|
| ⌘I | inspector |
| ⌥⌘Q | force quit |
| ⌘F | search |

## Use

The easiest way is to install the whole of Pomar OS: see the [install guide](https://github.com/Pomar-OS/pomar-os/blob/main/docs/INSTALL.en.md).

To study or run just this program on Ubuntu 24.04 with KDE Plasma 5, the code is in `src/` (with `src/comum/`, the library shared by the apps). Dependencies for each app are listed in step `75-macos.sh` of pomar-os.

The names shown on screen come from the brand package (`src/comum/marca.py`).

## Tests

The `teste_*.py` files run headless (`QT_QPA_PLATFORM=offscreen`) with fake data and services.

## License and authors

GPL-3.0. Created by **Alan Grossi** and **Claude** (Anthropic), 2026.

