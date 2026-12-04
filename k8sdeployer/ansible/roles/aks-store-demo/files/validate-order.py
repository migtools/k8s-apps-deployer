"""Submit a test order through the storefront and verify its database readback."""

import json
import sys
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4


HTTP = build_opener(ProxyHandler({}))


def validate():
    with HTTP.open("http://store-front/api/products", timeout=3) as response:
        products = json.load(response)
    if not isinstance(products, list) or not products:
        raise ValueError("Catalog is empty or invalid")

    product = products[0]
    customer_id = f"aks-store-validation-{uuid4()}"
    items = [{"productId": product["id"], "quantity": 1, "price": product["price"]}]
    submission = Request(
        "http://store-front/api/orders",
        data=json.dumps({"customerId": customer_id, "items": items}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with HTTP.open(submission, timeout=3) as response:
        if response.status != 201:
            raise ValueError(f"Order submission returned HTTP {response.status}")

    deadline = monotonic() + 30
    detail = "order not found"
    while monotonic() < deadline:
        try:
            with HTTP.open("http://makeline-service:3001/order/fetch", timeout=3) as response:
                orders = json.load(response)
        except (URLError, TimeoutError) as error:
            detail = str(error)
        else:
            for order in orders or []:
                if order["customerId"] != customer_id:
                    continue
                if not order.get("orderId") or order.get("status") != 0 or order.get("items") != items:
                    raise ValueError(f"Stored order for {customer_id} does not match the submitted order")
                print(f"Verified order {order['orderId']} for {customer_id}")
                return
            detail = "order not found"
        sleep(1)

    raise ValueError(f"Could not read order for {customer_id}: {detail}")


if __name__ == "__main__":
    try:
        validate()
    except (URLError, TimeoutError, ValueError, KeyError) as error:
        sys.exit(str(error))
