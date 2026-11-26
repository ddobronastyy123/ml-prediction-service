from flask import Flask, request, jsonify, Response
import json
import os
import pickle
import time
import urllib.request
from prometheus_client import Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST

app = Flask(__name__)

MODEL_PATH = os.getenv("MODEL_PATH", "/model/model.pkl")
LOGGER_URL = os.getenv("LOGGER_URL", "http://logger-service:5001/log")
MODEL_VERSION = "breast-cancer-v1.0"

PREDICTIONS_TOTAL = Counter(
    "ml_predictions_total", "Total predictions",
    ["model_version", "predicted_class"],
)
PREDICTION_LATENCY = Histogram(
    "ml_prediction_latency_seconds", "Prediction latency"
)
LOGGER_ERRORS_TOTAL = Counter("ml_logger_errors_total", "Logger service errors")
MODEL_INFO = Gauge("ml_model_info", "Model info", ["version"])
MODEL_INFO.labels(version=MODEL_VERSION).set(1)

_model = None


def get_model():
    global _model
    if _model is None:
        with open(MODEL_PATH, "rb") as f:
            _model = pickle.load(f)
    return _model


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "service": "prediction"})


@app.route("/predict", methods=["POST"])
def predict():
    start = time.time()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected JSON object"}), 400

    features = data.get("features")
    if not isinstance(features, list) or len(features) != 30:
        return jsonify({"error": "Expected exactly 30 numeric features"}), 400

    try:
        features = [float(value) for value in features]
    except (TypeError, ValueError):
        return jsonify({"error": "Features must be numeric"}), 400

    model = get_model()
    pred = int(model.predict([features])[0])
    proba = float(max(model.predict_proba([features])[0]))
    result = {
        "class": pred,
        "class_name": "malignant" if pred == 0 else "benign",
        "probability": proba,
    }
    PREDICTION_LATENCY.observe(time.time() - start)
    PREDICTIONS_TOTAL.labels(
        model_version=MODEL_VERSION, predicted_class=str(pred)
    ).inc()

    payload = json.dumps({
        "input_data": {"features": features},
        "prediction": result,
        "model_version": MODEL_VERSION,
    }).encode("utf-8")

    try:
        req = urllib.request.Request(
            LOGGER_URL,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status >= 400:
                LOGGER_ERRORS_TOTAL.inc()
                app.logger.warning(f"Logger returned {resp.status}")
    except Exception as e:
        LOGGER_ERRORS_TOTAL.inc()
        app.logger.error(f"Logger service error: {e}")

    return jsonify(result)


@app.route("/metrics", methods=["GET"])
def metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
