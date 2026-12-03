import io
import json
from urllib.error import HTTPError, URLError

import pytest
from fastapi.testclient import TestClient
from fintwin import bill_vision
from fintwin.app import create_app
from PIL import Image

_png = io.BytesIO()
Image.new("RGB", (24, 18), "white").save(_png, format="PNG")
PNG = _png.getvalue()


def test_read_image_requires_session_and_valid_image(tmp_path, monkeypatch):
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "test-key")
    client = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'vision.db'}"))
    assert client.post("/bills/read-image", content=PNG).status_code == 401
    session = client.post("/demo/session", json={"ledger_variant": "expanded"}).json()
    headers = {"Authorization": f"Bearer {session['token']}"}
    assert client.post("/bills/read-image", headers=headers, content=b"not an image").status_code == 422
    assert client.post("/bills/read-image", headers=headers, content=PNG + b"x" * bill_vision.MAX_IMAGE_BYTES).status_code == 413
    monkeypatch.setattr(bill_vision, "read_bill", lambda data, mime: {
        "items": [{"name": "Phở", "amount_vnd": 50000}], "total_vnd": 50000,
    })
    result = client.post("/bills/read-image", headers=headers, content=PNG)
    assert result.status_code == 200
    assert result.json()["items"][0]["amount_vnd"] == 50000


def test_provider_request_and_untrusted_result(monkeypatch):
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "test-key")
    seen = {}
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit):
            return json.dumps({"choices": [{"message": {"content": json.dumps({
                "items": [{"name": "Cà phê", "amount_vnd": 30000}, {"name": "Không rõ", "amount_vnd": "40000"}],
                "total_vnd": 70000,
            })}}]}).encode()
    def fake_open(request, timeout):
        seen.update(json.loads(request.data))
        assert request.full_url == "https://api.deepseek.com/chat/completions"
        return Response()
    monkeypatch.setattr(bill_vision, "urlopen", fake_open)
    result = bill_vision.read_bill(PNG, "image/png")
    assert seen["model"] == "deepseek-flash"
    assert seen["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert result["items"][1]["amount_vnd"] is None
    assert result["total_vnd"] == 70000


@pytest.mark.parametrize(("status", "expected"), [(401, "xác thực"), (402, "số dư"), (429, "giới hạn"), (400, "không chấp nhận ảnh")])
def test_provider_errors_are_actionable_without_exposing_upstream_detail(monkeypatch, status, expected):
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "test-key")
    def fail(request, timeout):
        raise HTTPError(request.full_url, status, "private provider detail", {}, None)
    monkeypatch.setattr(bill_vision, "urlopen", fail)
    with pytest.raises(bill_vision.VisionUnavailable) as error:
        bill_vision.read_bill(PNG, "image/png")
    assert expected in str(error.value)
    assert "private provider detail" not in str(error.value)


def test_provider_network_error_is_reported_without_sensitive_detail(monkeypatch):
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "test-key")
    def fail(request, timeout):
        raise URLError("private network detail")
    monkeypatch.setattr(bill_vision, "urlopen", fail)
    with pytest.raises(bill_vision.VisionUnavailable) as error:
        bill_vision.read_bill(PNG, "image/png")
    assert "không kết nối được DeepSeek" in str(error.value)
    assert "private network detail" not in str(error.value)


@pytest.mark.parametrize("image_format", ["BMP", "TIFF", "AVIF", "HEIF"])
def test_read_image_converts_additional_formats_to_jpeg(tmp_path, monkeypatch, image_format):
    monkeypatch.setenv("FINTWIN_DEEPSEEK_API_KEY", "test-key")
    client = TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'vision-formats.db'}"))
    session = client.post("/demo/session", json={"ledger_variant": "expanded"}).json()
    source = io.BytesIO()
    Image.new("RGB", (24, 18), "white").save(source, format=image_format)
    seen = {}
    def read(data, mime):
        seen.update(data=data, mime=mime)
        return {"items": [{"name": "Món", "amount_vnd": 50000}], "total_vnd": 50000}
    monkeypatch.setattr(bill_vision, "read_bill", read)
    response = client.post("/bills/read-image", headers={"Authorization": f"Bearer {session['token']}"}, content=source.getvalue())
    assert response.status_code == 200
    assert seen["mime"] == "image/jpeg"
    with Image.open(io.BytesIO(seen["data"])) as converted:
        assert converted.format == "JPEG"
        assert converted.size == (24, 18)


def test_converted_images_reject_invalid_and_oversized_dimensions():
    with pytest.raises(bill_vision.InvalidImage):
        bill_vision.normalize_image(b"not an image")
    image = io.BytesIO()
    Image.new("RGB", (8193, 1), "white").save(image, format="BMP")
    with pytest.raises(bill_vision.InvalidImage, match="kích thước"):
        bill_vision.normalize_image(image.getvalue())


@pytest.mark.parametrize("data", [b"\x89PNG\r\n\x1a\nfake", b"\xff\xd8\xfffake", b"GIF89afake", PNG[:24]])
def test_recognized_signature_is_not_sufficient_to_accept_an_image(data):
    with pytest.raises(bill_vision.InvalidImage):
        bill_vision.normalize_image(data)


@pytest.mark.parametrize("image_format", ["PNG", "JPEG", "GIF", "WEBP"])
def test_native_formats_also_enforce_dimension_limit(image_format):
    image = io.BytesIO()
    Image.new("RGB", (8193, 1), "white").save(image, format=image_format)
    with pytest.raises(bill_vision.InvalidImage, match="kích thước"):
        bill_vision.normalize_image(image.getvalue())
