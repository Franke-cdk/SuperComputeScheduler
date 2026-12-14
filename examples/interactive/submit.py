"""python -m examples.interactive.submit; uses the running controller's user API."""
import os
import shutil
import tkinter as tk
from pathlib import Path

from scs.common import private_root
from scs.sdk import Client
from scs.viewer import SessionViewer

c = Client.from_file(os.environ.get("SCS_CONNECTION_FILE", str(private_root() / "client.json")))
project = private_root() / "interactive-example"
source = project / "input"
source.mkdir(parents=True, exist_ok=True)
shutil.copyfile(Path(__file__).with_name("input") / "model.json", source / "model.json")
editor = c.submit(source, software="model-editor", mode="interactive", name="Interactive model example")
descriptor = editor.wait_ui()
print("Interactive session:", editor.id)
root = tk.Tk()
root.withdraw()
viewer = SessionViewer(root, editor, descriptor, project / "models")
viewer.top.bind("<Destroy>", lambda event: root.quit() if event.widget == viewer.top else None, add=True)
root.mainloop()
root.destroy()
# Closing this viewer disconnects. Use the main client or editor.cancel() to end the lease.
