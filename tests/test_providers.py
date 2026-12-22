import base64
import json

import pytest

from detection_ia.providers import (
    PROVIDERS,
    DetectorConfig,
    ProviderError,
    VisionLanguageDetector,
    build_prompt,
    create_detector,
)

IMAGE = b"\xff\xd8fake-jpeg"


class FakeHttp:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers, body, timeout):
        self.calls.append((url, headers, body))
        status, data = self.responses.pop(0)
        return status, json.dumps(data).encode() if not isinstance(data, bytes) else data


def _detector(provider, responses, **kw):
    cfg = DetectorConfig(provider=provider, model=kw.pop("model", "m"), api_key=kw.pop("api_key", "k"), **kw)
    http = FakeHttp(responses)
    return VisionLanguageDetector(cfg, http_post=http, sleep=lambda s: None), http


def test_gemini_request_and_response():
    answer = [{"label": "avion", "box_2d": [0, 0, 500, 500], "score": 0.8}]
    det, http = _detector("google", [(200, {"candidates": [{"content": {"parts": [
        {"text": "réflexion", "thought": True}, {"text": json.dumps(answer)}]}}]})],
        model="gemini-3.8-flash")
    found = det.detect(IMAGE, 640, 480, ["avions"])
    url, headers, body = http.calls[0]
    assert url == PROVIDERS["google"]["url"] + "/models/gemini-3.8-flash:generateContent"
    assert headers["x-goog-api-key"] == "k"
    parts = body["contents"][0]["parts"]
    assert base64.b64decode(parts[0]["inline_data"]["data"]) == IMAGE
    assert "box_2d" in parts[1]["text"] and '"avions"' in parts[1]["text"]
    assert "temperature" not in body["generationConfig"]
    assert found[0].box == pytest.approx((0, 0, 320, 240))
    assert found[0].label == "avions"


def test_anthropic_request_and_response():
    text = 'Résultat :\n```json\n[{"label": "bateaux", "bbox_2d": [0, 0, 1000, 1000], "score": 0.7}]\n```'
    det, http = _detector("anthropic", [(200, {"content": [{"type": "text", "text": text}]})],
                          model="claude-opus-5-5")
    found = det.detect(IMAGE, 100, 100, ["bateaux"])
    url, headers, body = http.calls[0]
    assert url.endswith("/v1/messages")
    assert headers["x-api-key"] == "k" and "anthropic-version" in headers
    content = body["messages"][0]["content"]
    assert content[0]["source"]["media_type"] == "image/jpeg"
    assert "bbox_2d" in content[1]["text"]
    assert found[0].box == (0, 0, 100, 100)


def test_openai_compatible_and_score_threshold():
    reply = '[{"label": "car", "bbox_2d": [0, 0, 10, 10], "score": 0.2},' \
            ' {"label": "car", "bbox_2d": [20, 20, 40, 40], "score": 0.9}]'
    det, http = _detector("openai", [(200, {"choices": [{"message": {"content": reply}}]})],
                          score_threshold=0.5)
    found = det.detect(IMAGE, 1000, 1000, ["voitures"])
    url, headers, body = http.calls[0]
    assert url == "https://api.openai.com/v1/chat/completions"
    assert headers["Authorization"] == "Bearer k"
    assert "max_completion_tokens" in body and "temperature" not in body
    assert body["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert len(found) == 1 and found[0].label == "voitures"


def test_ollama_without_key_and_custom_url():
    det, http = _detector("ollama", [(200, {"choices": [{"message": {"content": "[]"}}]})],
                          api_key="", api_url="http://192.168.1.10:11434/v1/")
    assert det.detect(IMAGE, 10, 10, ["x"]) == []
    url, headers, body = http.calls[0]
    assert url == "http://192.168.1.10:11434/v1/chat/completions"
    assert "Authorization" not in headers and body["max_tokens"] > 0


def test_retry_then_success():
    det, http = _detector("anthropic", [(529, {"error": {"message": "overloaded"}}),
                                        (200, {"content": [{"type": "text", "text": "[]"}]})])
    assert det.detect(IMAGE, 10, 10, ["x"]) == []
    assert len(http.calls) == 2


def test_errors_are_explicit():
    det, _ = _detector("google", [(401, {"error": {"message": "API key not valid"}})])
    with pytest.raises(ProviderError) as exc:
        det.detect(IMAGE, 10, 10, ["x"])
    assert exc.value.fatal and "clé API" in str(exc.value) and "API key not valid" in str(exc.value)

    det, _ = _detector("openai", [(200, {"unexpected": True})])
    with pytest.raises(ProviderError):
        det.detect(IMAGE, 10, 10, ["x"])

    det, _ = _detector("google", [])
    det.config.api_key = ""
    with pytest.raises(ProviderError, match="Clé API manquante"):
        det.detect(IMAGE, 10, 10, ["x"])


def test_prompt_contents():
    cfg = DetectorConfig(instructions="seulement les avions de ligne", pixel_size_text="0.5 m", max_objects=50)
    prompt = build_prompt(["avions", "hélicoptères"], 1024, 768, cfg)
    assert '"hélicoptères"' in prompt and "1024 x 768" in prompt
    assert "0.5 m" in prompt and "avions de ligne" in prompt and "at most 50" in prompt


def test_create_detector():
    assert isinstance(create_detector(DetectorConfig(provider="google", api_key="k")), VisionLanguageDetector)
    with pytest.raises(ProviderError):
        create_detector(DetectorConfig(provider="custom", api_url=""))


def test_local_detector_with_fake_pipeline():
    pil = pytest.importorskip("PIL.Image")
    import io
    from detection_ia.local_model import LocalOwlDetector

    buf = io.BytesIO()
    pil.new("RGB", (200, 100), "white").save(buf, "JPEG")
    seen = {}

    def factory(model, device):
        def pipe(image, candidate_labels, threshold):
            seen["labels"] = candidate_labels
            return [{"label": candidate_labels[0], "score": 0.8,
                     "box": {"xmin": 10, "ymin": 20, "xmax": 50, "ymax": 60}}]
        return pipe

    det = LocalOwlDetector(DetectorConfig(provider="local", score_threshold=0.2), pipeline_factory=factory)
    (d,) = det.detect(buf.getvalue(), 400, 200, ["avions"])
    assert "airplane" in seen["labels"][0]
    assert d.label == "avions" and d.box == pytest.approx((20, 40, 100, 120))


def test_redirect_is_refused_and_key_not_forwarded():
    """La clé API ne doit jamais partir vers la cible d'une redirection."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    received = []

    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(dict(self.headers))
            self.send_response(200)
            self.end_headers()

        do_POST = do_GET

        def log_message(self, *args):
            pass

    class Redirecting(Target):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/vol")
            self.send_header("Content-Length", "0")
            self.end_headers()

    target = HTTPServer(("127.0.0.1", 0), Target)
    source = HTTPServer(("127.0.0.1", 0), Redirecting)
    for server in (target, source):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        cfg = DetectorConfig(provider="custom", model="m", api_key="secret",
                             api_url=f"http://127.0.0.1:{source.server_port}/v1")
        with pytest.raises(ProviderError) as err:
            create_detector(cfg).detect(IMAGE, 10, 10, ["avions"])
    finally:
        for server in (target, source):
            server.shutdown()
            server.server_close()
    assert received == []
    assert err.value.status == 302 and err.value.fatal
    assert "redirection" in str(err.value)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://exemple.org/v1", "exemple.org/v1", "http://"])
def test_non_http_api_url_is_refused(url):
    with pytest.raises(ProviderError):
        create_detector(DetectorConfig(provider="custom", model="m", api_url=url))
