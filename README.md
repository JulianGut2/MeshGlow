# MeshGlow

Control three configured Bluetooth Mesh lights from Windows 11 with Python 3.13.
The CLI defaults to a status query. Each run waits for an authenticated beacon,
discovers a proxy and checks each reply. Bulbs 1, 2 and 3 use 0x0003, 0x0007 and 0x000B respectively.

## Run on the configured desktop

From the project directory in PowerShell, use the existing virtual environment.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe controller.py --status
.\.venv\Scripts\python.exe controller.py --bulb 1 --off
.\.venv\Scripts\python.exe controller.py --bulb 1 --on
.\.venv\Scripts\python.exe controller.py --bulb 2 --status
.\.venv\Scripts\python.exe controller.py --bulb 3 --status
.\.venv\Scripts\python.exe controller.py --all --status
.\.venv\Scripts\python.exe controller.py --all --off
.\.venv\Scripts\python.exe controller.py --all --on
```

Run one command at a time. Allow time for discovery. After a timeout, check
status before repeating a command because the light may have switched even
if its reply was lost. The CLI reports the model's state. It cannot measure
light output. All three bulbs have verified Generic OnOff bindings.
Use --all for sequential commands over one connection. If a bulb fails,
check the reported states before retrying.

## Set a color

With the virtual environment active, try these commands in PowerShell.

```powershell
python controller.py --bulb 1 --color blue
python controller.py --all --color red
python controller.py --bulb 2 --color "#FF8000"
python controller.py --all --color-status
```

Use red, orange, yellow, green, cyan, blue, purple, pink, magenta, white,
navy or six RGB hex digits. Quote codes beginning with # in PowerShell.
Each color sets hue, saturation and lightness together. This replaces the
previous brightness. For Bulls red, use `python controller.py --all --color "#CE1141"`.
Use --off for black. Turn bulbs back on with --on before changing color.
An off bulb stays off and reports an error. Other targets still run.
Color status prints the three raw Mesh values from 0 to 65535.
Each target needs the Lighting Key bound to its Light HSL Server.

## Local prerequisites

The existing Windows profile holds two private files under
`%LOCALAPPDATA%\MeshGlow`. Keep both outside Git and synced folders.

- `nrf_mesh_network.json` supplies the existing network and application keys.
  The original export predates the bindings on the bulbs.
- `controller-199b.sqlite` holds the last reserved sequence for source 0x199B.
  Do not delete, roll back, clone or recreate it. The controller commits each
  reservation before transmitting and tracks authenticated replies in mesh_rx.

This is a controller for an already configured network. A fresh checkout alone
cannot provision bulbs or establish a new source identity. If the live IV
or key phase changes, stop and reconcile the network state before sending.

## Code and tests

- `protocol.py` loads local credentials and derives Mesh keys.
- `mesh.py` handles Windows beacons, persistent counters, authenticated
  unsegmented access messages and proxy transport.
- `controller.py` implements Light HSL and Generic OnOff and checks power after each change.

Run the offline tests without contacting the lights.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```
