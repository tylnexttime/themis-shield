"""The cloud API key never enters a capture file, and a key is found in the content however JSON writes it.

The check that the key is not in the content ran after the payload was written to the capture file, and looked for the
key in the JSON text only, where a quotation mark or a backslash in it is escaped. Invented keys.
"""

import hashlib
import json

import httpx
import pytest

from themis_shield.cloud import ApiKeyCredential, CloudClient, CloudFailure, CloudSettings, Outbound
from themis_shield.cloud.openai_compat import canonical
from themis_shield.detectors.markings import MarkingClass

JOB = "JOB-2026-0001"
PLAIN = "sk-invented-0123456789"
ESCAPED = 'invented"key\\0123456789'


def opened(tmp_path, content, key=PLAIN, api="openai-compatible"):
    """Try to send one message; the failure code, the requests that left and the capture file's text."""
    sent = []

    def answer(request):
        sent.append(request)
        return httpx.Response(500)

    client = CloudClient(
        CloudSettings("https://cloud.example/v1", "example-model", api_key_env="KEY", api=api, capture_dir=tmp_path),
        credential=ApiKeyCredential("KEY", environ={} if key is None else {"KEY": key}),
        transport=httpx.MockTransport(answer),
    )
    raw = canonical({"model": "example-model", "messages": [{"role": "user", "content": content}],
                     "max_completion_tokens": 5, "stream": True})
    try:
        with pytest.raises(CloudFailure) as caught:
            client.open(Outbound(JOB, MarkingClass.NONE, raw, hashlib.sha256(raw).hexdigest(), True, ()))
    finally:
        client.close()
    capture = tmp_path / f"{JOB}.jsonl"
    return caught.value.code, sent, capture.read_text(encoding="utf-8") if capture.exists() else ""


@pytest.mark.parametrize("api", ["openai-compatible", "anthropic-messages"])
@pytest.mark.parametrize("key", [PLAIN, ESCAPED])
@pytest.mark.parametrize("wrap", ["the key is {}", '{{"key": {}}}'])
def test_a_key_in_the_content_is_refused_before_anything_is_written_or_sent(tmp_path, api, key, wrap):
    content = wrap.format(json.dumps(key) if wrap.startswith("{{") else key)
    code, sent, capture = opened(tmp_path, content, key, api)
    assert code == "CREDENTIAL_IN_PAYLOAD"
    assert sent == [] and capture == ""


def test_a_missing_key_leaves_no_record_of_a_package_that_never_left(tmp_path):
    code, sent, capture = opened(tmp_path, "A clean synthetic question.", None)
    assert code == "CREDENTIAL_UNAVAILABLE" and sent == [] and capture == ""


def test_clean_content_is_captured_and_sent_as_before(tmp_path):
    code, sent, capture = opened(tmp_path, "A clean synthetic question.")
    assert code == "CLOUD_HTTP" and len(sent) == 1
    assert json.loads(capture)["kind"] == "outbound" and PLAIN not in capture
