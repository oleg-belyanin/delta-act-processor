import argparse
import asyncio
import hashlib
import hmac
import io
import json
import os
import ssl
import struct
import subprocess
import threading
import time
import zlib
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
from PIL import Image


ACT_NUMBER = "СЗ83-1"
REFERENCE = {
    "schema": "stroybat_reference_v1",
    "act_number": ACT_NUMBER,
    "date": "07.12.2026",
    "client": "ООО Синтетический клиент",
    "object_number": "137-8104",
    "contract_number": "98-2602-10001",
    "address": "г. Москва, ул. Тестовая, д. 15",
    "executor_org": "ООО Синтетический подрядчик",
    "grand_total": 0,
    "items": [],
}


def _front_reading():
    return {
        "schema_version": "form15_order_front_v1",
        "document_heading": "ЗАКАЗ-НАРЯД №",
        "act_type": "service_order",
        "form_kind": "order_form15",
        "form_number": "15",
        "act_number": "83-1",
        "contract_number": "98-2602-10001",
        "contract_date": None,
        "city": "Москва",
        "date": "07.12.2026",
        "client": REFERENCE["client"],
        "object_number": "137-8104",
        "contact_phone": None,
        "address": REFERENCE["address"],
        "customer_person_name": None,
        "executor_org": REFERENCE["executor_org"],
        "executor_person_name": None,
        "items": [],
        "grand_total": 0,
        "executor_name": "Исполнитель Тестовый",
        "executor_signature_present": True,
        "customer_name": "Заказчик Тестовый",
        "customer_signature_present": True,
        "stamp_present": True,
        "field_issues": [],
    }


def _back_reading():
    return {
        "schema_version": "form15_acceptance_back_v1",
        "document_heading": "АКТ О ПРИЕМКЕ ВЫПОЛНЕННЫХ РАБОТ",
        "act_type": "service_acceptance",
        "form_kind": "acceptance_form15",
        "form_number": "15",
        "act_date": "07.12.2026",
        "executor_org": REFERENCE["executor_org"],
        "client": REFERENCE["client"],
        "passport_series": None,
        "passport_number": None,
        "order_number": "83-1",
        "order_date": "07.12.2026",
        "contract_number": "98-2602-10001",
        "contract_date": None,
        "cost_rub": "0",
        "cost_kop": "00",
        "defects_detected": False,
        "defects_text": None,
        "warranty": False,
        "executor_name": "Исполнитель Тестовый",
        "executor_signature_present": True,
        "customer_name": "Заказчик Тестовый",
        "customer_signature_present": True,
        "terms_contract_number": "98-2602-10001",
        "terms_contract_date": None,
        "terms_customer_name": "Заказчик Тестовый",
        "terms_customer_signature_present": True,
        "stamp_present": False,
        "field_issues": [],
    }


class StubState:
    def __init__(self):
        self.mode = "ok"
        self.delay = 0.0
        self.webhook_fail_once = False
        self.model_calls = 0
        self.webhook_requests = 0
        self.webhook_events = []
        self.webhook_errors = []
        self.gateway_errors = []


STATE = StubState()


class StubHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _json(self, status, value):
        body = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"status": "ok"})
        elif self.path == "/__state":
            self._json(200, {
                "model_calls": STATE.model_calls,
                "webhook_requests": STATE.webhook_requests,
                "webhook_events": STATE.webhook_events,
                "webhook_errors": STATE.webhook_errors,
                "gateway_errors": STATE.gateway_errors,
            })
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path == "/__control":
            body = self._body()
            STATE.mode = body.get("mode", "ok")
            STATE.delay = float(body.get("delay", 0))
            if "webhook_fail_once" in body:
                STATE.webhook_fail_once = bool(body["webhook_fail_once"])
            self._json(200, {"status": "ok"})
            return
        if self.path == "/hook":
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            STATE.webhook_requests += 1
            if STATE.webhook_fail_once:
                STATE.webhook_fail_once = False
                self._json(503, {"status": "retry"})
                return
            try:
                event = json.loads(raw)
                timestamp = self.headers["X-Act-Timestamp"]
                signature = self.headers["X-Act-Signature"]
                expected = hmac.new(
                    os.environ["STUB_WEBHOOK_SECRET"].encode(),
                    timestamp.encode() + b"." + raw,
                    hashlib.sha256,
                ).hexdigest()
                if not hmac.compare_digest(signature, f"sha256={expected}"):
                    raise ValueError("signature")
                if self.headers.get("X-Act-Event-Id") != event["event_id"]:
                    raise ValueError("event id")
                if set(event) != {
                    "event_id", "event_type", "request_id", "status_url", "job_status",
                    "verification_status", "occurred_at",
                }:
                    raise ValueError("payload")
                STATE.webhook_events.append(event)
                self._json(200, {"status": "accepted"})
            except Exception as exc:
                STATE.webhook_errors.append(type(exc).__name__)
                self._json(400, {"error": "invalid event"})
            return
        if self.path != "/v1/chat/completions":
            self._json(404, {"error": "not found"})
            return
        body = self._body()
        expected_key = os.environ.get("STUB_LLM_API_KEY", "")
        if expected_key and self.headers.get("Authorization") != f"Bearer {expected_key}":
            STATE.gateway_errors.append("authorization")
            self._json(401, {"error": "invalid synthetic key"})
            return
        expected_model = os.environ.get("STUB_EXPECT_MODEL", "")
        if expected_model and body.get("model") != expected_model:
            STATE.gateway_errors.append("model")
            self._json(400, {"error": "unexpected synthetic model"})
            return
        content = body["messages"][0]["content"]
        if not any(
            part.get("type") == "image_url"
            and part.get("image_url", {}).get("url", "").startswith("data:image/jpeg;base64,")
            for part in content
        ):
            STATE.gateway_errors.append("image")
            self._json(400, {"error": "missing synthetic image"})
            return
        STATE.model_calls += 1
        if STATE.delay:
            time.sleep(STATE.delay)
        if STATE.mode == "fail":
            self._json(500, {"error": "synthetic failure"})
            return
        text = "".join(
            part.get("text", "") for part in content
            if part.get("type") == "text"
        )
        result = _back_reading() if "оборотная сторона" in text.lower() else _front_reading()
        self._json(200, {
            "choices": [{"message": {"content": json.dumps(result, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        })


def serve_stub(port):
    webhook_port = int(os.environ.get("STUB_WEBHOOK_HTTP_PORT", "0"))
    if webhook_port:
        webhook = ThreadingHTTPServer(("0.0.0.0", webhook_port), StubHandler)
        threading.Thread(target=webhook.serve_forever, daemon=True).start()

    server = ThreadingHTTPServer(("0.0.0.0", port), StubHandler)
    cert = os.environ.get("STUB_TLS_CERT", "")
    key = os.environ.get("STUB_TLS_KEY", "")
    if cert or key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()


def jpeg(color):
    buffer = io.BytesIO()
    Image.new("RGB", (512, 700), color).save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def gif():
    buffer = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(buffer, format="GIF")
    return buffer.getvalue()


def oversized_png():
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 12000, 10000, 8, 2, 0, 0, 0)) + chunk(b"IEND", b"")


def docker(*args, capture=False):
    result = subprocess.run(
        ["docker", *args], check=True, text=True,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
    )
    return result.stdout.strip() if capture else ""


def sql(container, query):
    return docker("exec", container, "psql", "-U", "acts", "-d", "acts", "-Atc", query, capture=True)


class Regression:
    def __init__(self):
        self.base = os.getenv("ACT_E2E_BASE_URL", "https://localhost:18443")
        self.stub = os.getenv("ACT_E2E_STUB_URL", "http://127.0.0.1:18080")
        self.api_key = os.environ["ACT_E2E_API_KEY"]
        self.admin_password = os.environ["ACT_E2E_ADMIN_PASSWORD"]
        self.prefix = os.getenv("ACT_E2E_DOCKER_PREFIX", "act-processor-2010")
        self.images = {
            "front": jpeg("#f5f5f5"),
            "back": jpeg("#e8e8e8"),
            "replacement": jpeg("#dddddd"),
            "other": jpeg("#eeeeee"),
            "v1": jpeg("#f0f0f0"),
        }
        self.auth = {"Authorization": f"Bearer {self.api_key}"}
        self.client = httpx.Client(
            base_url=self.base,
            verify=os.environ["ACT_E2E_CA"],
            timeout=httpx.Timeout(120, connect=10),
        )
        self.stub_client = httpx.Client(
            base_url=self.stub, timeout=10,
            verify=os.environ["ACT_E2E_CA"] if self.stub.startswith("https://") else True,
        )
        self.static_dir = os.getenv("ACT_E2E_STATIC_DIR", "/data/acts")
        self.gateway_snapshots = []
        self.token = None
        self.checks = 0

    def check(self, condition, name):
        if not condition:
            raise AssertionError(name)
        self.checks += 1
        print(f"OK {name}")

    def combined_state(self):
        snapshots = [*self.gateway_snapshots, self.state()]
        events = {}
        for snapshot in snapshots:
            for event in snapshot["webhook_events"]:
                events.setdefault(event["event_id"], event)
        return {
            "model_calls": sum(snapshot["model_calls"] for snapshot in snapshots),
            "webhook_requests": sum(snapshot["webhook_requests"] for snapshot in snapshots),
            "webhook_events": list(events.values()),
            "webhook_errors": [error for snapshot in snapshots for error in snapshot["webhook_errors"]],
            "gateway_errors": [error for snapshot in snapshots for error in snapshot["gateway_errors"]],
        }

    def control(self, **body):
        response = self.stub_client.post("/__control", json=body)
        response.raise_for_status()

    def state(self):
        response = self.stub_client.get("/__state")
        response.raise_for_status()
        return response.json()

    def pages(self, request_id, sides=("front", "back"), replacement=None):
        result = []
        for index, side in enumerate(sides, 1):
            image_key = "replacement" if replacement and side == "back" else side
            if image_key not in self.images:
                image_key = "other"
            page = {
                "file_key": f"file-{index}",
                "source_photo_id": f"photo-{request_id}-{index}",
                "number": index,
                "document_type": "act",
                "document_subtype": "form15",
                "side": side,
                "required": True,
            }
            if replacement and side == "back":
                page["replaces_photo_id"] = replacement
            result.append((page, self.images[image_key]))
        return result

    def post(self, request_id, sides=("front", "back"), wait=True, reference=None,
             data_overrides=None, pages_override=None, files_override=None, auth=True):
        data = {
            "request_id": request_id,
            "engineer_id": "ENG-SYNTHETIC",
            "act_number": ACT_NUMBER,
            "task_type": "2",
            "act_type": "service_order",
            "pages": json.dumps([page for page, _ in pages_override] if pages_override is not None
                                else [page for page, _ in self.pages(request_id, sides)], ensure_ascii=False),
            "stroybat_data": json.dumps(reference or REFERENCE, ensure_ascii=False),
        }
        if data_overrides:
            data.update(data_overrides)
        page_files = files_override if files_override is not None else self.pages(request_id, sides)
        files = [("files", (f"page-{index}.jpg", content, "image/jpeg"))
                 for index, (_, content) in enumerate(page_files, 1)]
        return self.client.post(
            "/v2/process-act", params={"wait": str(wait).lower()}, data=data, files=files,
            headers=self.auth if auth else {},
        )

    def error(self, response, status, code):
        body = response.json()
        actual = (body.get("error") or {}).get("code")
        if response.status_code != status or actual != code:
            raise AssertionError(f"expected {status}/{code}, got {response.status_code}/{actual}")
        self.check(True, f"error {code}")
        if body["error"]["retryable"]:
            self.check(bool(response.headers.get("Retry-After")), f"retry-after {code}")

    def get_status(self, request_id, expected=200):
        response = self.client.get(f"/v2/process-act/{request_id}", headers=self.auth)
        self.check(response.status_code == expected, f"GET {request_id} {expected}")
        return response.json()

    def wait_completed(self, request_id, timeout=45):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            body = self.get_status(request_id)
            if body["job_status"] == "COMPLETED":
                return body
            if body["job_status"] == "FAILED":
                raise AssertionError(f"unexpected FAILED {request_id}")
            time.sleep(0.2)
        raise TimeoutError(request_id)

    def snapshot(self):
        counts = sql(f"{self.prefix}-db", """
            SELECT json_build_object(
                'jobs', (SELECT COUNT(*) FROM act_jobs),
                'pages', (SELECT COUNT(*) FROM act_pages),
                'revisions', (SELECT COUNT(*) FROM act_result_revisions),
                'files', (SELECT COUNT(*) FROM act_pages WHERE image_path <> '')
            )
        """)
        files = docker("exec", f"{self.prefix}-api", "python", "-c",
                       f"from pathlib import Path; import hashlib; p=Path('{self.static_dir}'); "
                       "print(hashlib.sha256(''.join(hashlib.sha256(x.read_bytes()).hexdigest() "
                       "for x in sorted(p.iterdir()) if x.is_file()).encode()).hexdigest())", capture=True)
        return json.loads(counts), files

    def run(self):
        if self.stub.startswith("https://"):
            gateway_health = self.stub_client.get("/health")
            self.check(gateway_health.status_code == 200, "HTTPS gateway health with trusted CA")
        response = self.client.get("/health")
        self.check(response.status_code == 200 and response.json() == {"status": "OK", "db": "connected"},
                   "HTTPS health")
        self.check(self.client.get("/").status_code == 200 and "text/html" in self.client.get("/").headers["content-type"],
                   "frontend through nginx")
        self.check(self.client.get("/v2/docs").status_code == 200, "RapiDoc through nginx")
        schema = self.client.get("/v2/openapi.json")
        self.check(schema.status_code == 200 and len(schema.json()["paths"]) == 4, "OpenAPI through nginx")

        self.error(self.post("REQ-UNAUTHORIZED", auth=False), 401, "UNAUTHORIZED")
        login = self.client.post("/api/auth/login", json={"username": "admin", "password": self.admin_password})
        self.check(login.status_code == 200 and login.json()["role"] == "admin", "operator login")
        self.token = login.json()["token"]
        operator_auth = {"Authorization": f"Bearer {self.token}"}
        acts_response = self.client.get("/api/acts", headers=operator_auth)
        self.check(acts_response.status_code == 200 and "total" in acts_response.json(), "operator acts")

        self.control(mode="ok", delay=0.8, webhook_fail_once=True)
        original_pages = self.pages("REQ-MAIN")
        response = self.post("REQ-MAIN", wait=False)
        self.check(response.status_code == 202 and response.json()["job_status"] in ("QUEUED", "PROCESSING"),
                   "v2 asynchronous submit")
        main = self.wait_completed("REQ-MAIN")
        self.check(main["verification_status"] == "ACCEPTED" and len(main["pages"]) == 2,
                   "v2 both sides accepted")
        self.check({page["detected_side"] for page in main["pages"]} == {"front", "back"},
                   "v2 detected sides")
        completed = datetime.fromisoformat(main["completed_at"].replace("Z", "+00:00"))
        expires = datetime.fromisoformat(main["expires_at"].replace("Z", "+00:00"))
        self.check((expires.year, expires.month, expires.day) ==
                   (completed.year + (completed.month + 2) // 12, (completed.month + 2) % 12 + 1, completed.day),
                   "v2 three calendar months TTL")

        calls = self.state()["model_calls"]
        repeated = self.post("REQ-MAIN", wait=False)
        self.check(repeated.status_code == 200 and repeated.json()["document_hash"] == main["document_hash"],
                   "v2 idempotent repeat")
        self.check(self.state()["model_calls"] == calls, "repeat without model")
        changed_reference = {**REFERENCE, "client": "ООО Другое синтетическое"}
        changed = self.post("REQ-MAIN", reference=changed_reference)
        self.check(changed.status_code == 422 and changed.json()["verification_status"] == "REJECTED",
                   "changed reference reverified")
        self.check(self.state()["model_calls"] == calls, "reverify without model")
        restored = self.post("REQ-MAIN")
        self.check(restored.status_code == 200, "reference restored without model")
        self.check(self.state()["model_calls"] == calls, "restore without model")

        replacement_pages = self.pages("REQ-REPLACEMENT", ("back",), replacement="photo-REQ-MAIN-2")
        calls = self.state()["model_calls"]
        replaced = self.post(
            "REQ-REPLACEMENT", ("back",), pages_override=replacement_pages,
            data_overrides={"replaces_request_id": "REQ-MAIN"},
        )
        self.check(replaced.status_code == 200 and replaced.json()["verification_status"] == "ACCEPTED",
                   "single photo replacement")
        self.check(self.state()["model_calls"] - calls == 2, "replacement OCR only changed side")

        acts = self.client.get("/api/acts", params={"limit": 100}, headers=operator_auth).json()["items"]
        act_id = next(item["id"] for item in acts if item["request_id"] == "REQ-REPLACEMENT")
        calls = self.state()["model_calls"]
        review = self.client.post(f"/api/acts/{act_id}/correct", headers=operator_auth,
                                  json={"action": "approve", "corrections": {}})
        self.check(review.status_code == 200 and review.json()["status"] == "ACCEPTED", "manual review")
        self.check(self.state()["model_calls"] == calls, "manual review without model")
        self.check(self.client.post(f"/api/acts/{act_id}/correct", headers=operator_auth,
                                    json={"action": "approve", "corrections": {}}).status_code == 409,
                   "duplicate review rejected")
        self.error(self.post("REQ-REPLACEMENT", ("back",), pages_override=replacement_pages,
                             data_overrides={"replaces_request_id": "REQ-MAIN"},
                             reference=changed_reference),
                   409, "REVIEW_ALREADY_COMPLETED")

        calls = self.state()["model_calls"]
        v1_data = {
            "request_id": "REQ-V1", "engineer_id": "ENG-SYNTHETIC", "act_number": ACT_NUMBER,
            "act_type": "service_order", "stroybat_data": json.dumps(REFERENCE, ensure_ascii=False),
        }
        v1 = self.client.post("/process-act", data=v1_data,
                              files={"image": ("v1.jpg", self.images["v1"], "image/jpeg")}, headers=self.auth)
        self.check(v1.status_code == 200 and v1.json()["status"] == "ACCEPTED", "v1 real pipeline")
        v1_repeat = self.client.post("/process-act", data=v1_data,
                                     files={"image": ("v1.jpg", self.images["v1"], "image/jpeg")}, headers=self.auth)
        self.check(v1_repeat.status_code == 200 and self.state()["model_calls"] > calls, "v1 repeat response")
        v1_calls = self.state()["model_calls"]
        self.client.post("/process-act", data=v1_data,
                         files={"image": ("v1.jpg", self.images["v1"], "image/jpeg")}, headers=self.auth)
        self.check(self.state()["model_calls"] == v1_calls, "v1 cached repeat without model")

        self.control(mode="ok", delay=0)
        self.error(self.post("REQ-INVALID-REQUEST", data_overrides={"task_type": "9"}), 400, "INVALID_REQUEST")
        self.error(self.post("REQ-INVALID-PAGES", files_override=[]), 400, "INVALID_PAGE_SET")
        self.error(self.post("REQ-MISSING-BACK", ("front",)), 400, "MISSING_REQUIRED_PAGE")
        self.error(self.post("REQ-INVALID-REFERENCE", data_overrides={"stroybat_data": "{}"}),
                   400, "INVALID_STROYBAT_DATA")
        self.error(self.client.get("/v2/process-act/REQ-UNKNOWN", headers=self.auth), 404, "REQUEST_NOT_FOUND")
        self.error(self.post("REQ-MAIN", data_overrides={"act_number": "СЗ83-OTHER"},
                             reference={**REFERENCE, "act_number": "СЗ83-OTHER"}),
                   409, "REQUEST_ID_CONFLICT")
        missing_photo_pages = self.pages("REQ-NO-PHOTO", ("back",), replacement="photo-does-not-exist")
        self.error(self.post("REQ-NO-PHOTO", ("back",), pages_override=missing_photo_pages,
                             data_overrides={"replaces_request_id": "REQ-MAIN"}), 404, "PHOTO_NOT_FOUND")

        self.control(mode="ok", delay=4)
        self.check(self.post("REQ-HOLD", wait=False).status_code == 202, "held job accepted")
        not_ready_pages = self.pages("REQ-NOT-READY", ("back",), replacement="photo-REQ-HOLD-2")
        self.error(self.post("REQ-NOT-READY", ("back",), pages_override=not_ready_pages,
                             data_overrides={"replaces_request_id": "REQ-HOLD"}), 409, "REQUEST_NOT_READY")
        self.error(self.post("REQ-QUEUE-FULL"), 429, "QUEUE_FULL")
        self.control(mode="ok", delay=0)
        self.wait_completed("REQ-HOLD")

        large_pages = self.pages("REQ-PAGE-LARGE")
        self.error(self.post("REQ-PAGE-LARGE", files_override=[
            (large_pages[0][0], self.images["front"] + b"0" * (20 * 1024 * 1024)),
            large_pages[1],
        ]), 413, "PAGE_TOO_LARGE")
        large_page = ({"file_key": "total", "source_photo_id": "photo-total", "number": 1,
                       "document_type": "act", "document_subtype": "form15", "side": "front"},
                      self.images["front"] + b"0" * (13 * 1024 * 1024))
        large_back = ({"file_key": "total-2", "source_photo_id": "photo-total-2", "number": 2,
                       "document_type": "act", "document_subtype": "form15", "side": "back"},
                      self.images["back"] + b"0" * (13 * 1024 * 1024))
        self.error(self.post("REQ-TOTAL-LARGE", pages_override=[large_page, large_back],
                             files_override=[large_page, large_back]), 413, "REQUEST_TOO_LARGE")
        invalid_pages = self.pages("REQ-INVALID-IMAGE")
        self.error(self.post("REQ-INVALID-IMAGE", files_override=[
            (invalid_pages[0][0], b"not-an-image"), invalid_pages[1],
        ]), 415, "INVALID_IMAGE")
        type_pages = self.pages("REQ-INVALID-TYPE")
        self.error(self.post("REQ-INVALID-TYPE", files_override=[
            (type_pages[0][0], gif()), type_pages[1],
        ]), 415, "INVALID_IMAGE_TYPE")
        complex_pages = self.pages("REQ-COMPLEX")
        self.error(self.post("REQ-COMPLEX", files_override=[
            (complex_pages[0][0], oversized_png()), complex_pages[1],
        ]), 415, "IMAGE_TOO_COMPLEX")

        self.control(mode="fail", delay=0)
        failed = self.post("REQ-MODEL-FAIL", wait=True)
        self.error(failed, 503, "MODEL_UNAVAILABLE")
        self.check(self.get_status("REQ-MODEL-FAIL")["job_status"] == "FAILED", "failed result persisted")
        self.control(mode="ok", delay=0)
        recovered = self.post("REQ-MODEL-FAIL", wait=True)
        self.check(recovered.status_code == 200 and recovered.json()["job_status"] == "COMPLETED",
                   "failed retry recovered")

        gateway_container = os.getenv("ACT_E2E_GATEWAY_CONTAINER", "")
        if gateway_container:
            self.control(mode="ok", delay=0)
            self.gateway_snapshots.append(self.state())
            docker("stop", gateway_container)
            try:
                unavailable = self.post("REQ-GATEWAY-DOWN", wait=True)
                self.error(unavailable, 503, "MODEL_UNAVAILABLE")
                self.check(self.get_status("REQ-GATEWAY-DOWN")["job_status"] == "FAILED",
                           "gateway outage persisted as FAILED")
            finally:
                docker("start", gateway_container)
            deadline = time.monotonic() + 30
            while True:
                try:
                    if self.stub_client.get("/health").status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if time.monotonic() > deadline:
                    raise TimeoutError("gateway recovery")
                time.sleep(0.2)
            restored = self.post("REQ-GATEWAY-DOWN", wait=True)
            self.check(restored.status_code == 200 and restored.json()["job_status"] == "COMPLETED",
                       "gateway network recovery")

        expired = self.post("REQ-EXPIRED")
        self.check(expired.status_code == 200, "expiration fixture completed")
        sql(f"{self.prefix}-db",
            "UPDATE act_jobs SET expires_at = NOW() - INTERVAL '1 second' WHERE request_id = 'REQ-EXPIRED'")
        self.error(self.client.get("/v2/process-act/REQ-EXPIRED", headers=self.auth), 410, "RESULT_EXPIRED")

        before, files_before = self.snapshot()
        docker("stop", f"{self.prefix}-api")
        docker("stop", f"{self.prefix}-db")
        docker("start", f"{self.prefix}-api")
        docker("restart", f"{self.prefix}-nginx")
        deadline = time.monotonic() + 90
        while True:
            try:
                health = self.client.get("/health")
                if health.status_code == 200 and health.json().get("db") == "unavailable":
                    break
            except (httpx.HTTPError, ValueError):
                pass
            if time.monotonic() > deadline:
                raise TimeoutError("API startup without database")
            time.sleep(0.5)
        self.error(self.post("REQ-DB-DOWN"), 503, "DB_UNAVAILABLE")
        docker("start", f"{self.prefix}-db")
        docker("restart", f"{self.prefix}-api")
        docker("restart", f"{self.prefix}-nginx")
        deadline = time.monotonic() + 60
        while True:
            try:
                health = self.client.get("/health")
                if health.status_code == 200 and health.json().get("db") == "connected":
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                raise TimeoutError("database restart")
            time.sleep(0.5)
        after, files_after = self.snapshot()
        self.check(after == before and files_after == files_before, "jobs pages revisions files survive restart")
        self.check(self.get_status("REQ-REPLACEMENT")["result"]["review_status"] == "APPROVED",
                   "review survives restart")

        deadline = time.monotonic() + 15
        while True:
            state = self.combined_state()
            event_types = {event["event_type"] for event in state["webhook_events"]}
            if {"job.completed", "job.failed", "verification.completed"} <= event_types:
                break
            if time.monotonic() > deadline:
                raise TimeoutError("webhooks")
            time.sleep(0.2)
        self.check(not state["webhook_errors"], "webhook HMAC and payload")
        self.check(not state["gateway_errors"], "gateway Bearer model and JPEG checks")
        self.check(state["webhook_requests"] > len(state["webhook_events"]), "webhook retry delivered")
        self.check(len({event["event_id"] for event in state["webhook_events"]}) == len(state["webhook_events"]),
                   "webhook unique event ids")

        retention_file = f"{self.static_dir}/retention-old.jpg"
        docker("exec", f"{self.prefix}-api", "python", "-c",
               "import os, time; from pathlib import Path; "
               f"p=Path('{retention_file}'); p.write_bytes(b'synthetic'); "
               "os.utime(p, (time.time() - 2 * 86400, time.time() - 2 * 86400))")
        sql(f"{self.prefix}-db", f"""
            INSERT INTO acts (request_id, image_path, status, created_at)
            VALUES ('REQ-RETENTION', '{retention_file}', 'ACCEPTED', NOW() - INTERVAL '2 days');
            INSERT INTO audit_log (username, method, action, status_code, success, ts)
            VALUES ('synthetic', 'GET', 'retention-test', 200, TRUE, NOW() - INTERVAL '2 days')
        """)
        cleanup = docker("exec", f"{self.prefix}-api", "python", "-c",
                         "import asyncio; from services.retention_service import run_once; "
                         "print(asyncio.run(run_once()))", capture=True)
        self.check("'photos': 1" in cleanup and "'records': 1" in cleanup and "'audit': 1" in cleanup,
                   "retention executed")
        remaining = sql(f"{self.prefix}-db", """
            SELECT json_build_object(
                'old_files', (SELECT COUNT(*) FROM act_pages WHERE image_path LIKE '%retention-old%'),
                'anonymized', (SELECT COUNT(*) FROM acts WHERE request_id='REQ-RETENTION' AND anonymized_at IS NOT NULL
                               AND recognized_data IS NULL AND stroybat_data IS NULL),
                'old_audit', (SELECT COUNT(*) FROM audit_log WHERE action='retention-test'),
                'main_revisions', (SELECT COUNT(*) FROM act_result_revisions WHERE request_id='REQ-REPLACEMENT')
            )
        """)
        retained = json.loads(remaining)
        self.check(retained["anonymized"] == 1 and retained["old_audit"] == 0 and retained["main_revisions"] >= 2,
                   "retention anonymizes only old data")
        exists = docker("exec", f"{self.prefix}-api", "python", "-c",
                        f"from pathlib import Path; print(Path('{retention_file}').exists())", capture=True)
        self.check(exists == "False", "retention file removed")

        state = self.combined_state()
        print(json.dumps({
            "result": "OK", "checks": self.checks,
            "model_calls": state["model_calls"],
            "webhook_events": len(state["webhook_events"]),
            "persistent": before,
        }, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve-stub", action="store_true")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.serve_stub:
        serve_stub(args.port)
    else:
        Regression().run()


if __name__ == "__main__":
    main()
