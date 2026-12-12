"""Environment-wide OpenAI Responses settings for the activation Reviewer."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
import re
from urllib.parse import urlsplit

import httpx

from credential_vault import Secret


class ProviderError(ValueError):
    pass


@dataclass(frozen=True)
class Provider:
    base_url: str
    strong_model: str
    cheap_model: str
    api_key: Secret | None

    def for_decision(self, decision):
        context = decision.get("context") or {}
        return self.cheap_model if context.get("activation_probe") is True else self.strong_model

    @property
    def headers(self):
        return {"Authorization": "Bearer " + self.api_key.reveal()} if self.api_key else {}


def validate_url(value):
    if (not isinstance(value, str) or len(value) > 1024
            or not re.fullmatch(r"[\x21-\x7e]+", value) or "\\" in value or "%" in value):
        raise ProviderError("URL API không hợp lệ.")
    try:
        parts = urlsplit(value.rstrip("/"))
        parts.port
    except ValueError:
        raise ProviderError("URL API không hợp lệ.") from None
    if (parts.scheme not in ("https", "http") or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.query or parts.fragment
            or not re.fullmatch(r"(?:/[A-Za-z0-9_.-]+)*", parts.path)
            or any(piece in (".", "..") for piece in parts.path.split("/"))):
        raise ProviderError("Nhập URL gốc của API, ví dụ https://api.openai.com/v1.")
    origin = f"{parts.scheme}://{parts.netloc.lower()}"
    configured_origins = os.environ.get("SUPERVISOR_REVIEWER_ALLOWED_ORIGINS", "")
    allowed = {item.strip().lower() for item in configured_origins.split(",") if item.strip()}
    if allowed and origin not in allowed:
        raise ProviderError("Địa chỉ API chưa được phép trên môi trường này.")
    return origin + parts.path


def load_row(db):
    return db.execute("SELECT base_url,strong_model,cheap_model,key_id,ciphertext FROM reviewer_provider").fetchone()


def settings(row):
    if not row:
        return {"base_url": "", "strong_model": "", "cheap_model": "", "has_api_key": False}
    return {"base_url": row[0], "strong_model": row[1], "cheap_model": row[2], "has_api_key": row[3] is not None}


def _binding(url):
    return ("reviewer-provider|" + url).encode("ascii")


def load_key(row, vault):
    return Secret(vault.decrypt(row[3], _binding(row[0]), bytes(row[4]))) if row[3] is not None else None


def configured_provider(row, vault):
    if not row:
        return None
    return Provider(validate_url(row[0]), row[1], row[2], load_key(row, vault))


def _completed_response(content, content_type):
    if content_type.partition(";")[0].strip().lower() != "text/event-stream":
        return json.loads(content)

    stream = content.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    *frames, unfinished = stream.split("\n\n")
    invalid_stream = "Luồng OpenAI Responses không kết thúc hợp lệ."
    if unfinished.strip():
        raise ProviderError(invalid_stream)

    completed = None
    for frame in frames:
        data = []
        event_name = ""
        for line in frame.split("\n"):
            field, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if field == "event":
                event_name = value
            elif field == "data":
                data.append(value)
        if not data:
            continue
        payload = "\n".join(data)
        if payload == "[DONE]" and completed is not None:
            continue
        event = json.loads(payload)
        kind = event["type"]
        if (completed is not None or event_name not in ("", "message", kind)
                or kind in ("error", "response.failed", "response.incomplete")):
            raise ProviderError(invalid_stream)
        if kind == "response.completed":
            completed = event["response"]
    if completed is None:
        raise ProviderError(invalid_stream)
    return completed


def connection_test(provider, model):
    schema = {"type": "object", "additionalProperties": False, "required": ["ok"],
              "properties": {"ok": {"type": "boolean"}}}
    try:
        with httpx.Client(timeout=12, trust_env=False, follow_redirects=False) as client:
            with client.stream("POST", provider.base_url + "/responses", headers=provider.headers, json={
                "model": model, "input": 'For this connection test, return {"ok":true}.',
                "store": False, "text": {"format": {"type": "json_schema", "name": "connection_test",
                                                    "strict": True, "schema": schema}},
            }) as response:
                if response.status_code in (401, 403):
                    raise ProviderError("Endpoint từ chối API key hoặc quyền truy cập model.")
                response.raise_for_status()
                content = bytearray()
                for chunk in response.iter_bytes():
                    if len(content) + len(chunk) > 64 * 1024:
                        raise ProviderError("Phản hồi thử kết nối vượt giới hạn.")
                    content.extend(chunk)
        body = _completed_response(content, response.headers.get("content-type", ""))
        values = [item["text"] for output in body["output"] if output["type"] == "message"
                  for item in output["content"] if item["type"] == "output_text"]
        result = json.loads("".join(values))
        if (body["status"] != "completed" or not isinstance(result, dict)
                or result.keys() != {"ok"} or result["ok"] is not True):
            raise ProviderError("Model không trả kết quả OpenAI Responses đúng định dạng.")
    except (httpx.HTTPError, KeyError, TypeError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise ProviderError("Không thử được OpenAI Responses. Kiểm tra URL và model.") from None


def test_and_save(db, vault, data):
    if not isinstance(data, dict) or set(data) != {"base_url", "strong_model", "cheap_model", "api_key"}:
        raise ProviderError("Cấu hình LLM không hợp lệ.")
    url = validate_url(data["base_url"])
    models = (data["strong_model"], data["cheap_model"])
    if any(not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,199}", model)
           for model in models):
        raise ProviderError("Nhập ID model hợp lệ.")
    key = data["api_key"]
    if not isinstance(key, str) or (key and not re.fullmatch(r"[\x21-\x7e]{1,2048}", key)):
        raise ProviderError("API key không hợp lệ.")
    old = load_row(db)
    secret = Secret(key) if key else None
    if old and url == old[0] and not key:
        secret = load_key(old, vault)
    provider = Provider(url, *models, secret)
    for tier, model in zip(("strong", "cheap"), models):
        try:
            connection_test(provider, model)
        except ProviderError as failure:
            raise ProviderError(f"Model {tier} — {failure}") from None
    db.execute("SELECT pg_advisory_xact_lock(hashtext('reviewer-provider'))")
    if old != load_row(db):
        raise ProviderError("Cấu hình vừa thay đổi. Hãy tải lại rồi thử lại.")
    key_id, cipher = vault.encrypt(_binding(url), secret.reveal()) if secret else (None, None)
    db.execute("""
        INSERT INTO reviewer_provider(base_url,strong_model,cheap_model,key_id,ciphertext) VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT (singleton) DO UPDATE SET base_url=excluded.base_url,strong_model=excluded.strong_model,
            cheap_model=excluded.cheap_model,
            key_id=excluded.key_id,ciphertext=excluded.ciphertext
    """, (url, *models, key_id, cipher))
    return settings((url, *models, key_id, cipher))
