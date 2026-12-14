"""Original CPU XOR training, requires an admin-provisioned compatible PyTorch environment."""
import hashlib
import json
import os
from pathlib import Path

import torch
from torch import nn

source, out = Path(os.environ["SCS_INPUT_DIR"]), Path(os.environ["SCS_OUTPUT_DIR"])
params = json.loads(Path(os.environ["SCS_PARAMS_FILE"]).read_text(encoding="utf-8"))
torch.set_num_threads(int(os.environ.get("OMP_NUM_THREADS", "1")))
torch.manual_seed(7)
data = {"x": [[0., 0.], [0., 1.], [1., 0.], [1., 1.]], "y": [[0.], [1.], [1.], [0.]]}
signature = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
x, y = torch.tensor(data["x"]), torch.tensor(data["y"])
model = nn.Sequential(nn.Linear(2, 8), nn.Tanh(), nn.Linear(8, 1))
optimizer = torch.optim.Adam(model.parameters(), lr=0.05)
loss_fn = nn.BCEWithLogitsLoss()
start, epochs = 0, int(params.get("epochs", 1000))
if (source / "checkpoint.pt").exists():
    saved = torch.load(source / "checkpoint.pt", map_location="cpu", weights_only=True)
    if saved["dataset_sha256"] != signature:
        raise ValueError("checkpoint_dataset_mismatch")
    model.load_state_dict(saved["model"])
    optimizer.load_state_dict(saved["optimizer"])
    torch.set_rng_state(saved["rng_state"])
    start = saved["epoch"]
if not start < epochs <= 100000:
    raise ValueError("invalid_target_epochs")
for epoch in range(start + 1, epochs + 1):
    model.train()
    optimizer.zero_grad()
    loss = loss_fn(model(x), y)
    loss.backward()
    optimizer.step()
    if epoch % 50 == 0 or epoch == epochs:
        torch.save({"epoch": epoch, "model": model.state_dict(), "optimizer": optimizer.state_dict(),
                    "rng_state": torch.get_rng_state(), "dataset_sha256": signature}, out / "checkpoint.pt.tmp")
        os.replace(out / "checkpoint.pt.tmp", out / "checkpoint.pt")
        progress = {"epoch": epoch, "epochs": epochs, "loss": float(loss.detach())}
        (out / "progress.tmp").write_text(json.dumps(progress))
        os.replace(out / "progress.tmp", out / "progress.json")
        print(json.dumps(progress), flush=True)
model.eval()
with torch.no_grad():
    predictions = torch.sigmoid(model(x)).flatten().tolist()
(out / "predictions.json").write_text(json.dumps({"probabilities": predictions, "labels": [int(p >= 0.5) for p in predictions]}))
torch.save(model.state_dict(), out / "weights.pt")
