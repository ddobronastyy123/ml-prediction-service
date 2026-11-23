from flask import Flask, request, jsonify, Response
import psycopg2
import json
import os
import pickle
import time
from prometheus_client import Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST

app = Flask(__name__)

MODEL_PATH = os.getenv("MODEL_PATH", "/model/model.pkl")

PREDICTIONS_TOTAL = Counter(
    "ml_predictions_total",
    "Total number of predictions",
    ["model_version", "predicted_class"],
)
PREDICTION_LATENCY = Histogram(
    "ml_prediction_latency_seconds",
    "Prediction latency in seconds",
)
DB_ERRORS_TOTAL = Counter(
    "ml_db_errors_total",
    "Total number of DB write errors",
)
MODEL_INFO = Gauge("ml_model_info", "Model info", ["version"])
MODEL_INFO.labels(version="breast-cancer-v1.0").set(1)


def get_db():
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "10.0.2.4"),
        dbname=os.getenv("DB_NAME", "ml_predictions"),
        user=os.getenv("DB_USER", "ml_app"),
        password=os.getenv("DB_PASSWORD", "StrongPassword"),
        sslmode=os.getenv("DB_SSLMODE", "require"),
    )


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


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

    with open(MODEL_PATH, "rb") as f:
        model = pickle.load(f)

    pred = int(model.predict([features])[0])
    proba = float(max(model.predict_proba([features])[0]))
    result = {
        "class": pred,
        "class_name": "malignant" if pred == 0 else "benign",
        "probability": proba,
    }
    PREDICTION_LATENCY.observe(time.time() - start)
    PREDICTIONS_TOTAL.labels(
        model_version="breast-cancer-v1.0",
        predicted_class=str(pred),
    ).inc()

    try:
        conn = get_db()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO predictions (input_data, prediction, model_version) VALUES (%s, %s, %s)",
                    (
                        json.dumps({"features": features}),
                        json.dumps(result),
                        "breast-cancer-v1.0",
                    ),
                )
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        DB_ERRORS_TOTAL.inc()
        app.logger.error("DB error: %s", e)

    return jsonify(result)


@app.route("/metrics", methods=["GET"])
def metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
