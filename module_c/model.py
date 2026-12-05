"""Explicitly configured, OpenAI-compatible JSON chat client for Module C."""

import hashlib
import http.client
import json
import math
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .budget import BudgetError, BudgetLedger


class ModelError(RuntimeError):
    """A model was misconfigured or failed to return the requested JSON object."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward a credential or evidence bundle to a redirect target.
        return None


def _finite_number(value, name, minimum=0.0):
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ModelError(f"{name} must be a finite number.") from exc
    if not math.isfinite(result) or result < minimum:
        raise ModelError(f"{name} must be finite and at least {minimum}.")
    return result


def _tokens(value):
    return value if type(value) is int and value >= 0 else None


def _reject_constant(value):
    raise ValueError(f"Invalid JSON number {value}.")


def _json_object(content):
    if not isinstance(content, str):
        raise ModelError("The model response has no JSON text.")
    obj = json.loads(content, parse_constant=_reject_constant)
    if not isinstance(obj, dict):
        raise ModelError("The model response must be a JSON object.")
    return obj


class ModelClient:
    """One request per call, with a record for every success and failure.

    The base URL includes the provider's API prefix, e.g. an internal /v1.
    Rates are optional flat RMB prices per million input/output tokens. When
    rates or usage are missing the estimated cost stays unknown.
    """

    def __init__(self, base_url, model, api_key=None, *, temperature=0,
                 max_tokens=1600, timeout=45, input_rate=None, output_rate=None, budget=None):
        if not isinstance(base_url, str) or not isinstance(model, str) or not model.strip():
            raise ModelError("Configure AIAA_MODEL_BASE_URL and AIAA_MODEL_NAME.")
        url = urlsplit(base_url)
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ModelError("Supply a base URL without credentials, query, or fragment.")
        if url.scheme != "https" and not (local and url.scheme == "http"):
            raise ModelError("Use HTTPS for remote providers or HTTP on loopback.")
        base = base_url.rstrip("/")
        self.endpoint = base if base.endswith("/chat/completions") else base + "/chat/completions"
        self.model = model.strip()
        self._api_key = api_key
        self.temperature = _finite_number(temperature, "temperature")
        if self.temperature > 2:
            raise ModelError("temperature must be between 0 and 2.")
        try:
            self.max_tokens = int(str(max_tokens))
        except (TypeError, ValueError) as exc:
            raise ModelError("max_tokens must be a positive integer.") from exc
        if self.max_tokens < 1:
            raise ModelError("max_tokens must be a positive integer.")
        self.timeout = _finite_number(timeout, "timeout", 0.001)
        self.input_rate = None if input_rate is None else _finite_number(input_rate, "input_rate")
        self.output_rate = None if output_rate is None else _finite_number(output_rate, "output_rate")
        if budget is not None and None in (self.input_rate, self.output_rate):
            raise ModelError("A budgeted call requires both input and output RMB prices per million tokens.")
        self.budget = budget
        self._opener = build_opener(_NoRedirect())
        self.calls = []

    @classmethod
    def from_env(cls):
        return cls(
            os.getenv("AIAA_MODEL_BASE_URL"), os.getenv("AIAA_MODEL_NAME"),
            os.getenv("AIAA_MODEL_API_KEY"),
            temperature=os.getenv("AIAA_MODEL_TEMPERATURE", "0"),
            max_tokens=os.getenv("AIAA_MODEL_MAX_TOKENS", "1600"),
            timeout=os.getenv("AIAA_MODEL_TIMEOUT", "45"),
            input_rate=os.getenv("AIAA_MODEL_INPUT_RMB_PER_MTOK"),
            output_rate=os.getenv("AIAA_MODEL_OUTPUT_RMB_PER_MTOK"),
            budget=BudgetLedger.from_env(),
        )

    def complete(self, system, payload):
        start = time.monotonic()
        record = dict(model=self.model, temperature=self.temperature, max_tokens=self.max_tokens,
                      prompt_tokens=None, completion_tokens=None, cost_rmb=None, status="error",
                      request_sent=False)
        reservation = None
        try:
            request_data = {
                "model": self.model, "temperature": self.temperature, "max_tokens": self.max_tokens,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system + "\nReturn only a JSON object."},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False, allow_nan=False)},
                ],
            }
            data = json.dumps(request_data, ensure_ascii=False, allow_nan=False).encode()
            record["request_sha256"] = hashlib.sha256(data).hexdigest()
            headers = {"Content-Type": "application/json", "Accept": "application/json"}
            if self._api_key:
                headers["Authorization"] = "Bearer " + self._api_key
            request = Request(self.endpoint, data=data, headers=headers, method="POST")
            if self.budget is not None:
                reservation = self.budget.reserve(len(data), self.max_tokens, self.input_rate,
                                                  self.output_rate, record["request_sha256"])
                record.update(reservation)
            record["request_sent"] = True
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read(8_000_001)
            if len(raw) > 8_000_000:
                raise ModelError("The provider returned an oversized response.")
            body = _json_object(raw.decode("utf-8"))
            usage = body.get("usage")
            if isinstance(usage, dict):
                inp = _tokens(usage.get("prompt_tokens"))
                out = _tokens(usage.get("completion_tokens"))
                record.update(prompt_tokens=inp, completion_tokens=out)
                if None not in (inp, out, self.input_rate, self.output_rate):
                    record["cost_rmb"] = (inp * self.input_rate + out * self.output_rate) / 1_000_000
            choices = body.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise ModelError("The provider returned no completion choice.")
            choice = choices[0]
            if choice.get("finish_reason") not in (None, "stop"):
                raise ModelError("The provider returned an incomplete completion.")
            message = choice.get("message")
            result = _json_object(message.get("content") if isinstance(message, dict) else None)
            record["status"] = "ok"
            return result
        except HTTPError as exc:
            exc.close()
            record["error"] = f"Provider returned HTTP {exc.code}."
            raise ModelError(record["error"]) from exc
        except (URLError, OSError, http.client.HTTPException) as exc:
            record["error"] = f"Connection to model failed ({type(exc).__name__})."
            raise ModelError(record["error"]) from exc
        except ModelError as exc:
            record["error"] = str(exc)
            raise
        except BudgetError as exc:
            record["error"] = str(exc)
            raise ModelError(record["error"]) from exc
        except (ValueError, TypeError) as exc:
            record["error"] = f"Invalid JSON request or response ({type(exc).__name__})."
            raise ModelError(record["error"]) from exc
        finally:
            settlement_error = None
            if reservation is not None:
                try:
                    record.update(self.budget.settle(reservation["budget_reservation_id"],
                                                     record["prompt_tokens"], record["completion_tokens"]))
                except BudgetError as exc:
                    record["budget_state"] = "settlement_failed"
                    record["budget_error"] = str(exc)
                    if record["status"] == "ok":
                        record.update(status="error", error=str(exc))
                        settlement_error = exc
            record["latency_ms"] = round((time.monotonic() - start) * 1000, 2)
            self.calls.append(record)
            if settlement_error is not None:
                raise ModelError(str(settlement_error)) from settlement_error
