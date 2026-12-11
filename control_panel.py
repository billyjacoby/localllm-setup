import json
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import ttk
from urllib.request import urlopen

base = Path(__file__).resolve().parent
config = json.loads((base / "config.json").read_text(encoding="utf-8-sig"))
port = config.get("port", 8080)
local = f"http://127.0.0.1:{port}"
lan = next((host for host in config.get("listen", []) if host != "127.0.0.1"), "127.0.0.1")
window = tk.Tk()
window.title("Local models")
window.geometry("470x240")
panel = ttk.Frame(window, padding=18)
panel.pack(fill="both", expand=True)
status = ttk.Label(panel, text="Checking availability…")
status.pack(anchor="w")
ttk.Label(panel, text="LAN API address").pack(anchor="w", pady=(12, 0))
address = tk.StringVar(value=f"http://{lan}:{port}/v1")
ttk.Entry(panel, textvariable=address, state="readonly", width=50).pack(anchor="w")
def copy():
    window.clipboard_clear()
    window.clipboard_append(config["api_key"])
    note.configure(text="API key copied.")
row = ttk.Frame(panel)
row.pack(anchor="w", pady=12)
ttk.Button(row, text="Copy API key", command=copy).pack(side="left")
ttk.Button(row, text="Open chat", command=lambda: webbrowser.open(local)).pack(side="left", padx=6)
note = ttk.Label(panel, text="The first message loads a model. Games take priority.")
note.pack(anchor="w")
def refresh():
    try:
        with urlopen(local + "/health", timeout=1) as response:
            state = json.load(response)
        text = "Game detected · finishing the current reply" if state["finishing_turn"] else "Paused for gaming" if state["gaming"] else "Available · " + (state["backend"] or "models unloaded")
    except OSError:
        text = "LAN service offline"
    status.configure(text=text)
    window.after(3000, refresh)
refresh()
window.mainloop()
