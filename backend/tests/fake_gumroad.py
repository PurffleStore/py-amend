"""A stand-in for Gumroad's license API, to try the payment flow without paying: python -m tests.fake_gumroad"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

PRODUCT = "test-product"
PRO_KEY, PREMIUM_KEY = "11111111-AAAAAAAA-BBBBBBBB-CCCCCCCC", "22222222-AAAAAAAA-BBBBBBBB-DDDDDDDD"


def purchase(tier: str, **more) -> dict:
    return {"product_id": PRODUCT, "product_name": "Py-Amend", "email": "buyer@example.test", "variants": f"({tier})", "recurrence": "monthly", "sale_timestamp": "2026-12-27T10:00:00Z", "test": True,
            "refunded": False, "disputed": False, "dispute_won": False, "chargebacked": False, "subscription_ended_at": None, "subscription_cancelled_at": None, "subscription_failed_at": None} | more


class FakeGumroad:
    def __init__(self, port: int = 0):
        self.sold, self.asked, self.is_broken = {PRO_KEY: purchase("Pro"), PREMIUM_KEY: purchase("Premium")}, [], False
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
                fake.asked.append(form)
                found = fake.sold.get(form.get("license_key")) if form.get("product_id") == PRODUCT and self.path == "/v2/licenses/verify" else None
                status = 500 if fake.is_broken else 200 if found else 404
                body = json.dumps({"success": True, "uses": 1, "purchase": found} if status == 200 else {"success": False, "message": "That license does not exist for the provided product."}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_port}/v2"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    fake = FakeGumroad(8199)
    print(f"GUMROAD_API_BASE={fake.address}\nGUMROAD_PRODUCT_ID={PRODUCT}\nPro key: {PRO_KEY}\nPremium key: {PREMIUM_KEY}", flush=True)
    threading.Event().wait()
