"""Original CPU XOR example; requires an admin-provisioned compatible TensorFlow/Keras."""
import json
import os
from pathlib import Path

os.environ["CUDA_VISIBLE_DEVICES"] = ""
import tensorflow as tf

tf.config.set_visible_devices([], "GPU")
tf.config.threading.set_intra_op_parallelism_threads(int(os.environ.get("OMP_NUM_THREADS", "1")))
tf.config.threading.set_inter_op_parallelism_threads(1)
tf.keras.utils.set_random_seed(7)
source, out = Path(os.environ["SCS_INPUT_DIR"]), Path(os.environ["SCS_OUTPUT_DIR"])
params = json.loads(Path(os.environ["SCS_PARAMS_FILE"]).read_text(encoding="utf-8"))
x = tf.constant([[0.,0.], [0.,1.], [1.,0.], [1.,1.]])
y = tf.constant([[0.], [1.], [1.], [0.]])
start = 0
if (source / "checkpoint.keras").exists():
    # Only load a checkpoint produced by this trusted example/environment.
    model = tf.keras.models.load_model(source / "checkpoint.keras", safe_mode=True)
    start = json.loads((source / "resume.json").read_text())["epoch"]
else:
    model = tf.keras.Sequential([tf.keras.Input((2,)), tf.keras.layers.Dense(8, activation="tanh"), tf.keras.layers.Dense(1, activation="sigmoid")])
    model.compile(optimizer=tf.keras.optimizers.Adam(0.05), loss="binary_crossentropy")
epochs = int(params.get("epochs", 500))
if not start < epochs <= 100000:
    raise ValueError("invalid_target_epochs")
for epoch in range(start + 1, epochs + 1):
    model.reset_metrics()
    loss = float(model.train_on_batch(x, y))
    if epoch % 25 == 0 or epoch == epochs:
        model.save(out / "checkpoint.tmp.keras")
        os.replace(out / "checkpoint.tmp.keras", out / "checkpoint.keras")
        progress = {"epoch": epoch, "epochs": epochs, "loss": loss}
        (out / "progress.tmp").write_text(json.dumps(progress))
        os.replace(out / "progress.tmp", out / "progress.json")
        (out / "resume.json").write_text(json.dumps({"epoch": epoch}))
        print(json.dumps(progress), flush=True)
predictions = model(x, training=False).numpy().flatten().tolist()
(out / "predictions.json").write_text(json.dumps({"probabilities": predictions, "labels": [int(p >= 0.5) for p in predictions]}))
