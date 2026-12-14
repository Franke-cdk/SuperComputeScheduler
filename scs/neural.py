"""A real deterministic 2-4-1 neural network, full-batch SGD; no ML dependencies."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import random

from .common import Problem, atomic_json, child, positive, read_json


MAX_EPOCHS = 100000


def checkpoint_info(output, files, params):
    """Retain a verified descriptor only. The weights expire with the other server files."""
    entry = next((f for f in files if f["path"] == "checkpoint.json"), None)
    if not entry or not 0 < entry["size"] <= 65536:
        return None
    try:
        with child(output, "checkpoint.json").open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) != entry["size"] or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            return None
        saved = json.loads(raw)
        if (saved["format"] != "scs-mlp-v1" or saved["architecture"] != [2, 4, 1]
                or saved["optimizer"]["algorithm"] != "full-batch-sgd"
                or saved["optimizer"]["learning_rate"] != params.get("learning_rate", 1.0)
                or type(saved["epoch"]) is not int or not 0 <= saved["epoch"] <= MAX_EPOCHS):
            return None
        return {"file": entry, "epoch": saved["epoch"]}
    except (OSError, KeyError, ValueError, TypeError, RecursionError, Problem):
        return None


def continuation_inputs(job):
    # Ignore the rest of both trees, including any earlier input checkpoint.
    return [job["training_checkpoint"]["file"]] + [
        entry for entry in job["inputs"] if entry["path"].casefold() == "dataset.json"]


def train(source, output, params):
    dataset_file = source / "dataset.json"
    data = read_json(dataset_file) if dataset_file.exists() else {"x": [[0, 0], [0, 1], [1, 0], [1, 1]], "y": [0, 1, 1, 0]}
    x, y = data["x"], data["y"]
    if not isinstance(x, list) or not 1 <= len(x) <= 1024 or len(x) != len(y):
        raise ValueError("invalid_dataset")
    for row, label in zip(x, y):
        if len(row) != 2 or type(label) not in {int, float} or label not in {0, 1} or any(type(v) not in {int, float} or not math.isfinite(v) for v in row):
            raise ValueError("invalid_dataset")
    signature = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    epochs = positive(params.get("epochs", 2000), "epochs", 1, MAX_EPOCHS)
    every = positive(params.get("checkpoint_every", 100), "checkpoint_every", 1, 10000)
    lr = params.get("learning_rate", 1.0)
    if type(lr) not in {int, float} or not 0 < lr <= 5:
        raise ValueError("invalid_learning_rate")
    rng = random.Random(7)
    model = {"w1": [[rng.uniform(-1, 1) for _ in range(2)] for _ in range(4)], "b1": [0.0] * 4,
             "w2": [rng.uniform(-1, 1) for _ in range(4)], "b2": 0.0}
    start = 0
    if params.get("resume_checkpoint"):
        checkpoint = read_json(child(source, params["resume_checkpoint"]))
        if checkpoint["format"] != "scs-mlp-v1" or checkpoint["dataset_sha256"] != signature or checkpoint["optimizer"]["learning_rate"] != lr:
            raise ValueError("checkpoint_dataset_or_optimizer_mismatch")
        model, start = checkpoint["model"], checkpoint["epoch"]
        if start >= epochs:
            raise ValueError("target_epochs_must_exceed_checkpoint_epoch")
    def forward(row):
        h = [math.tanh(sum(w * v for w, v in zip(weights, row)) + b) for weights, b in zip(model["w1"], model["b1"])]
        z = sum(w * v for w, v in zip(model["w2"], h)) + model["b2"]
        p = 1 / (1 + math.exp(-max(-700, min(700, z))))
        return h, p
    def report(epoch, writer):
        predictions = [forward(row)[1] for row in x]
        loss = -sum(label * math.log(max(p, 1e-12)) + (1 - label) * math.log(max(1 - p, 1e-12)) for p, label in zip(predictions, y)) / len(y)
        accuracy = sum((p >= 0.5) == bool(label) for p, label in zip(predictions, y)) / len(y)
        progress = {"epoch": epoch, "epochs": epochs, "loss": loss, "accuracy": accuracy, "learning_rate": lr}
        writer.writerow(progress)
        atomic_json(output / "checkpoint.json", {"format": "scs-mlp-v1", "epoch": epoch, "dataset_sha256": signature,
                    "architecture": [2, 4, 1], "model": model, "optimizer": {"algorithm": "full-batch-sgd", "learning_rate": lr}})
        atomic_json(output / "progress.json", progress)
        print(json.dumps(progress), flush=True)
        return predictions, progress
    with (output / "metrics.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["epoch", "epochs", "loss", "accuracy", "learning_rate"])
        writer.writeheader()
        report(start, writer)
        for epoch in range(start + 1, epochs + 1):
            dw1, db1, dw2, db2 = [[0.0, 0.0] for _ in range(4)], [0.0] * 4, [0.0] * 4, 0.0
            for row, label in zip(x, y):
                h, p = forward(row)
                delta = (p - label) / len(y)
                db2 += delta
                for i in range(4):
                    dw2[i] += delta * h[i]
                    hidden = delta * model["w2"][i] * (1 - h[i] * h[i])
                    db1[i] += hidden
                    for k in range(2):
                        dw1[i][k] += hidden * row[k]
            model["b2"] -= lr * db2
            for i in range(4):
                model["w2"][i] -= lr * dw2[i]
                model["b1"][i] -= lr * db1[i]
                for k in range(2):
                    model["w1"][i][k] -= lr * dw1[i][k]
            if epoch % every == 0 or epoch == epochs:
                predictions, progress = report(epoch, writer)
                stream.flush()
        atomic_json(output / "model.json", model)
        atomic_json(output / "predictions.json", {"probabilities": predictions, "labels": [int(p >= 0.5) for p in predictions],
                    "accuracy": progress["accuracy"], "loss": progress["loss"]})
