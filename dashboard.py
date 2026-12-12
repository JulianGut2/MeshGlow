# Desktop controls for my three MeshGlow bulbs.
import asyncio
import colorsys
import logging
import os
import queue
import sys
from pathlib import Path
import threading
import tkinter as tk
from tkinter import colorchooser

from bleak.exc import BleakError

import mesh
from controller import BULBS, Light

BG = "#10131c"
PANEL = "#1c2231"
TEXT = "#f5f6ff"
MUTED = "#b2bdd4"
MINT = "#74ebcd"
BUTTON = "#30394f"
ALL = tuple(BULBS)


def hue_hex(degrees):
    rgb = colorsys.hsv_to_rgb(degrees / 360, 1, 1)
    return "#" + "".join(f"{round(channel * 255):02X}" for channel in rgb)


async def party_mode(lights, targets, stop, report):
    # Start each powered bulb a third of a turn apart on the color wheel.
    active = []
    for n in targets:
        if stop.is_set():
            return "Party stopped."
        if await lights[n].status():
            active.append(n)
        else:
            report("state", n, "Off")
    if not active:
        return "Turn on a bulb before starting Party Mode."

    report("progress", "Party Mode is running. Pick a color or press Stop to finish.")
    angle = 0
    while not stop.is_set():
        for index, n in enumerate(active):
            if stop.is_set():
                break
            hue = (angle + index * 360 // len(active)) % 360
            # Keep lightness constant and wait for each Mesh acknowledgement.
            # Skip the extra readback used for a static color.
            await lights[n].send_hsl(32768, round(hue * 65535 / 360), 65535)
            report("state", n, f"On   {hue_hex(hue)}")
            # Spread the changes across the room without queuing stale frames.
            for _ in range(18 // len(active)):
                if stop.is_set():
                    break
                await asyncio.sleep(0.05)
        angle = (angle + 137) % 360
    return "Party stopped. Bulbs keep their last color."


async def run_command(lights, targets, action, color, report):
    if action == "party":
        return await party_mode(lights, targets, color, report)
    # Wait for each reply so one missed bulb doesn't hide the other results.
    failed = []
    for number in targets:
        light = lights[number]
        report("progress", f"Checking bulb {number}...")
        try:
            if action == "color":
                await light.set_color(color)
                state = f"On   {color}"
            else:
                methods = {"status": light.status, "on": light.turn_on, "off": light.turn_off}
                state = "On" if await methods[action]() else "Off"
        except (mesh.MeshError, OSError, BleakError) as exc:
            if isinstance(exc, mesh.MeshError) and "Bulb is off" in str(exc):
                state = "Off"
                failed.append(f"{number} off")
            else:
                state = "Unknown"
                failed.append(f"{number} unconfirmed")
        report("state", number, state)
    if failed:
        return "Check bulbs: " + ", ".join(failed) + ". Turn on or refresh and retry."
    return f"Confirmed {len(targets)} of {len(targets)}."


class Worker:
    # Only the main thread touches Tk. Bluetooth runs on its own event loop.
    def __init__(self):
        self.commands = queue.SimpleQueue()
        self.events = queue.SimpleQueue()
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.start, daemon=True)
        self.thread.start()

    def report(self, *event):
        self.events.put(event)

    def start(self):
        asyncio.set_event_loop(self.loop)
        self.task = self.loop.create_task(self.run())
        try:
            self.loop.run_until_complete(self.task)
        except asyncio.CancelledError:
            pass
        finally:
            self.loop.run_until_complete(self.loop.shutdown_asyncgens())
            self.loop.close()

    def stop(self):
        if not self.loop.is_closed():
            self.loop.call_soon_threadsafe(lambda: self.task.cancel())

    async def next_command(self, timeout=None):
        end = self.loop.time() + timeout if timeout else None
        while not end or self.loop.time() < end:
            if not self.commands.empty():
                return self.commands.get()
            await asyncio.sleep(0.06)
        return None

    async def run(self):
        while True:
            command = await self.next_command()
            try:
                self.report("progress", "Finding your Mesh network...")
                async with mesh.connect() as proxy:
                    lights = {n: Light(proxy, n) for n in ALL}
                    while command:
                        message = await run_command(lights, *command, self.report)
                        self.report("done", message)
                        command = None
                        if message.startswith("Check") or not proxy.client.is_connected:
                            break
                        # Release the proxy after a minute of inactivity.
                        command = await self.next_command(60)
                        if command and not proxy.client.is_connected:
                            self.commands.put(command)
                            command = None
            except Exception as exc:
                logging.warning("Bluetooth session ended (%s)", type(exc).__name__)
                if command:
                    self.report("done", f"{type(exc).__name__}: check Bluetooth and retry Refresh.")


class Dashboard:
    def __init__(self, root, worker):
        self.root, self.worker = root, worker
        root.title("MeshGlow")
        root.configure(bg=BG)
        root.resizable(False, False)
        self.buttons = []
        self.states = {}
        self.target = tk.IntVar(value=0)
        self.busy = False
        self.pending_colors = {}
        self.party_stop = None
        self.after_party = None
        body = tk.Frame(root, bg=BG, padx=24, pady=18)
        body.pack()
        head = tk.Frame(body, bg=BG)
        head.pack(fill="x")
        self.label(head, "MeshGlow", 21, TEXT, BG).pack(side="left")
        self.button(head, "Refresh", lambda: self.send("status", ALL)).pack(side="right")
        self.info = self.label(body, "Ready", 10, MUTED, BG)
        self.info.pack(anchor="w", pady=(3, 14))

        power = self.card(body)
        bar = tk.Frame(power, bg=PANEL)
        bar.pack(fill="x", pady=(0, 10))
        self.label(bar, "Power", 14).pack(side="left")
        self.button(bar, "All off", lambda: self.send("off", ALL)).pack(side="right")
        self.button(bar, "All on", lambda: self.send("on", ALL), MINT).pack(side="right", padx=8)
        for n in ALL:
            row = tk.Frame(power, bg=PANEL)
            row.pack(fill="x", pady=3)
            self.label(row, f"Bulb {n}", 11).pack(side="left")
            self.states[n] = self.label(row, "Unknown", 10, MUTED)
            self.states[n].pack(side="left", padx=16)
            for action in ("off", "on"):
                self.button(row, action.title(), lambda a=action, i=n: self.send(a, (i,)),
                            width=6).pack(side="right", padx=(8, 0))

        self.party_button = self.button(
            body, "Party Mode", self.toggle_party, "#7145D6"
        )
        self.party_button.pack(fill="x", pady=(0, 12), ipady=3)

        picker = self.card(body)
        self.label(picker, "Color target", 10, MUTED).pack(anchor="w", pady=(0, 4))
        targets = tk.Frame(picker, bg=PANEL)
        targets.pack(fill="x", pady=(0, 12))
        for n in (0, *ALL):
            tk.Radiobutton(targets, text=f"Bulb {n}" if n else "All bulbs", value=n,
                           variable=self.target, indicatoron=False, bg=BUTTON, fg=TEXT,
                           selectcolor="#6455bc", activebackground="#6455bc",
                           activeforeground=TEXT, relief="flat", bd=0, pady=7,
                           font=("Segoe UI", 10), cursor="hand2").pack(
                               side="left", expand=True, fill="x", padx=2)
        top = tk.Frame(picker, bg=PANEL)
        top.pack(fill="x")
        self.label(top, "Color", 14).pack(side="left")
        self.preview = tk.Button(top, command=self.choose, relief="flat", width=12,
                                 font=("Consolas", 11, "bold"), cursor="hand2")
        self.preview.pack(side="right")
        self.strip = tk.Canvas(picker, width=444, height=43, bg=PANEL, highlightthickness=0,
                               takefocus=True, cursor="crosshair")
        self.strip.pack(pady=10)
        for x in range(420):
            self.strip.create_line(x+12, 8, x+12, 35, fill=hue_hex(360*x/419))
        for event in ("<Button-1>", "<B1-Motion>"):
            self.strip.bind(event, self.pick)
        for key, direction in (("<Left>", -1), ("<Right>", 1)):
            self.strip.bind(key, lambda e, step=direction: self.select(hue_hex((self.hue+step)%360)))
        presets = tk.Frame(picker, bg=PANEL)
        presets.pack(fill="x")
        for name, code in (("Bulls red", "#CE1141"), ("Bears orange", "#C83803"),
                           ("White", "#FFFFFF"), ("Custom", None)):
            self.button(presets, name, self.choose if not code else lambda c=code: self.select(c),
                        lock=False).pack(side="left", expand=True, fill="x", padx=2)
        self.label(body, "Pick a color to send it to the selected lights. Off bulbs stay off.", 10, MUTED, BG).pack(anchor="w")
        self.select("#CE1141", preview_only=True)
        self.send("status", ALL)
        root.after(80, self.poll)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def label(self, parent, text, size, fg=TEXT, bg=PANEL):
        return tk.Label(parent, text=text, font=("Segoe UI", size, "bold" if size>10 else "normal"),
                        bg=bg, fg=fg, anchor="w")

    def card(self, parent):
        frame = tk.Frame(parent, bg=PANEL, padx=16, pady=14)
        frame.pack(fill="x", pady=(0, 12))
        return frame

    def button(self, parent, text, command, bg=BUTTON, width=0, lock=True):
        btn = tk.Button(parent, text=text, command=command, bg=bg, fg=BG if bg==MINT else TEXT,
                        relief="flat", borderwidth=0, font=("Segoe UI", 10, "bold"),
                        padx=11, pady=6, cursor="hand2", width=width,
                        activebackground="#acfae7", activeforeground=BG)
        if lock:
            self.buttons.append(btn)
        return btn

    def choose(self):
        code = colorchooser.askcolor(self.color, parent=self.root, title="Choose a color")[1]
        if code:
            self.select(code)

    def pick(self, event):
        self.strip.focus_set()
        self.select(hue_hex(360 * max(0, min(419, event.x-12)) / 419))

    def select(self, code, *, preview_only=False):
        if code.lower() == "#000000":
            self.info.config(text="Use Off for black. Pick another color.")
            return
        self.color = code.upper()
        r, g, b = bytes.fromhex(code[1:])
        self.hue = round(colorsys.rgb_to_hsv(r, g, b)[0]*360)
        self.preview.config(text=self.color, bg=code, fg=BG if 2*r+5*g+b>1100 else TEXT)
        x = 12 + round(self.hue*419/360)
        self.strip.delete("cursor")
        self.strip.create_rectangle(x-4, 5, x+4, 37, outline=TEXT, width=3,
                                    fill=code, tags="cursor")

        if not preview_only:
            if self.party_stop is not None:
                self.stop_party()
            number = self.target.get()
            # Keep only the latest choice per bulb while Bluetooth is busy.
            for bulb in ((number,) if number else ALL):
                self.pending_colors[bulb] = self.color
            self.send_pending()

    def send_pending(self):
        if self.busy or not self.pending_colors:
            return
        color = next(iter(self.pending_colors.values()))
        targets = tuple(n for n in ALL if self.pending_colors.get(n) == color)
        for number in targets:
            del self.pending_colors[number]
        self.send("color", targets, color)

    def toggle_party(self):
        if self.party_stop is not None:
            self.stop_party()
        elif not self.busy:
            self.busy = True
            self.party_stop = threading.Event()
            self.party_button.config(text="Stop Party", bg="#AE3060")
            self.info.config(text="Starting Party Mode...")
            self.worker.commands.put((ALL, "party", self.party_stop))

    def stop_party(self):
        self.party_stop.set()
        self.info.config(text="Stopping Party Mode...")
        for btn in self.buttons:
            btn.config(state="disabled")

    def send(self, action, targets, color=None):
        if self.party_stop is not None:
            self.after_party = (action, targets, color)
            self.stop_party()
            return
        if self.busy:
            return
        self.busy = True
        self.info.config(text="Waiting for the bulbs...")
        for btn in self.buttons:
            btn.config(state="disabled")
        self.worker.commands.put((targets, action, color))

    def poll(self):
        while not self.worker.events.empty():
            kind, *args = self.worker.events.get()
            if kind == "state":
                n, state = args
                self.states[n].config(text=state, fg=MINT if state.startswith("On") else MUTED)
            else:
                self.info.config(text=args[0], wraplength=450, justify="left")
                if kind == "done":
                    self.busy = False
                    if self.party_stop is not None:
                        self.party_stop = None
                        self.party_button.config(text="Party Mode", bg="#7145D6")
                    if self.after_party:
                        command = self.after_party
                        self.after_party = None
                        self.send(*command)
                    else:
                        self.send_pending()
                    if self.busy:
                        continue
                    for btn in self.buttons:
                        btn.config(state="normal")
        self.root.after(80, self.poll)

    def close(self):
        if self.party_stop is not None:
            self.party_stop.set()
        self.worker.stop()
        self.root.destroy()


def create_window():
    # Python 3.13 on Windows can look inside the venv for the Tcl runtime.
    folder = Path(sys.base_prefix) / "tcl"
    for name, version in (("tcl", tk.TclVersion), ("tk", tk.TkVersion)):
        library = folder / f"{name}{version}"
        if library.is_dir():
            os.environ.setdefault(name.upper() + "_LIBRARY", str(library))
    return tk.Tk()


if __name__ == "__main__":
    window = create_window()
    worker = Worker()
    Dashboard(window, worker)
    window.mainloop()
    worker.thread.join(timeout=5)
