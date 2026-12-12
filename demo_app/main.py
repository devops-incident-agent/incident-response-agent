"""Demo shop (Application B): the app our agents monitor and repair.

Fault injection: set the FAULT_MODE environment variable.
  none   -> healthy (default)
  errors -> about half of /checkout requests fail with HTTP 500
  slow   -> every request takes about 2 extra seconds
On Render, changing FAULT_MODE triggers a new deploy, which acts as a "bad release".
"""

import logging
import os
import random
import time

from fastapi import FastAPI, HTTPException, Request
from prometheus_client import Counter, Histogram, make_asgi_app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("demo_shop")

app = FastAPI(title="Demo Shop")
app.mount("/metrics", make_asgi_app())

REQUESTS = Counter(
    "http_requests_total", "Total HTTP requests", ["method", "path", "status"]
)
LATENCY = Histogram(
    "http_request_duration_seconds", "Request latency in seconds", ["path"]
)

PRODUCTS = {
    1: {"id": 1, "name": "Keyboard", "price": 49.0},
    2: {"id": 2, "name": "Mouse", "price": 19.0},
    3: {"id": 3, "name": "Monitor", "price": 199.0},
}


def fault_mode() -> str:
    return os.getenv("FAULT_MODE", "none").lower()


@app.middleware("http")
async def record_metrics(request: Request, call_next):
    path = request.url.path
    if path.startswith("/metrics"):
        return await call_next(request)
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        label = route.path if route else path
        LATENCY.labels(label).observe(time.perf_counter() - start)
        REQUESTS.labels(request.method, label, str(status)).inc()


@app.get("/health")
def health():
    return {"status": "ok", "fault_mode": fault_mode()}


@app.get("/products")
def list_products():
    if fault_mode() == "slow":
        time.sleep(2)
    return list(PRODUCTS.values())


@app.get("/products/{product_id}")
def get_product(product_id: int):
    if product_id not in PRODUCTS:
        raise HTTPException(status_code=404, detail="Product not found")
    return PRODUCTS[product_id]


@app.post("/checkout")
def checkout(order: dict):
    mode = fault_mode()
    if mode == "slow":
        time.sleep(2)
    if mode == "errors" and random.random() < 0.5:
        log.error(
            "Checkout failed: KeyError 'discount_code' in apply_discount() [demo_fault_mode=errors]"
        )
        raise HTTPException(status_code=500, detail="Internal Server Error")

    items = order.get("items", [])
    total = sum(PRODUCTS[i]["price"] for i in items if i in PRODUCTS)
    log.info("Checkout ok: %d items, total=%.2f", len(items), total)
    return {"status": "paid", "total": total}
