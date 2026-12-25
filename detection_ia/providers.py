"""Fournisseurs d'IA pour la détection d'objets (sans dépendance à QGIS).

Deux familles :

- les modèles de vision et de langage (Gemini, Claude, GPT, Mistral, Ollama…) :
  l'image et la liste des objets sont envoyées dans une requête, le modèle répond
  par une liste JSON de boîtes normalisées (0-1000) ;
- un détecteur local à vocabulaire ouvert (OWLv2 via Hugging Face ``transformers``),
  voir ``local_model.py``.

Les appels HTTP passent par une fonction ``http_post(url, headers, body, timeout)``
injectable, ce qui permet de tester la construction des requêtes et la lecture des
réponses sans réseau.
"""

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .core import parse_detections
from .i18n import N_, tr

PROVIDERS = {
    "google": {
        "label": N_("Google Gemini (recommandé)"),
        "api": "google",
        "url": "https://generativelanguage.googleapis.com/v1beta",
        "needs_key": True,
        "models": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.1-pro-preview",
                   "gemini-3.5-flash-lite", "gemini-2.5-flash"],
        "key_url": "https://aistudio.google.com/apikey",
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "api": "anthropic",
        "url": "https://api.anthropic.com/v1",
        "needs_key": True,
        "models": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
        "key_url": "https://console.anthropic.com/",
    },
    "openai": {
        "label": "OpenAI",
        "api": "openai",
        "url": "https://api.openai.com/v1",
        "needs_key": True,
        "models": ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6-luna"],
        "key_url": "https://platform.openai.com/api-keys",
    },
    "mistral": {
        "label": "Mistral AI",
        "api": "openai",
        "url": "https://api.mistral.ai/v1",
        "needs_key": True,
        "models": ["mistral-medium-latest", "pixtral-large-latest", "mistral-small-latest"],
        "key_url": "https://console.mistral.ai/",
    },
    "ollama": {
        "label": N_("Ollama (local, Qwen3-VL…)"),
        "api": "openai",
        "url": "http://localhost:11434/v1",
        "needs_key": False,
        "models": ["qwen3-vl:8b", "qwen3-vl:32b", "qwen2.5vl:7b"],
        "key_url": "https://ollama.com/library/qwen3-vl",
    },
    "custom": {
        "label": N_("Personnalisé (compatible OpenAI)"),
        "api": "openai",
        "url": "",
        "needs_key": False,
        "models": [],
        "key_url": "",
    },
    "local": {
        "label": N_("Détecteur local OWLv2 (transformers, hors ligne)"),
        "api": "local",
        "url": "",
        "needs_key": False,
        "models": ["google/owlv2-base-patch16-ensemble", "google/owlv2-large-patch14-ensemble",
                   "google/owlvit-base-patch32"],
        "key_url": "https://huggingface.co/docs/transformers/tasks/zero_shot_object_detection",
    },
}

ANTHROPIC_VERSION = "2023-06-01"
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}


class ProviderError(RuntimeError):
    """Erreur renvoyée par un fournisseur (message lisible en français)."""

    def __init__(self, message, status=None, fatal=False):
        super().__init__(message)
        self.status = status
        #: Erreur qui se reproduira sur toutes les tuiles (clé invalide, modèle inconnu…)
        self.fatal = fatal


@dataclass
class DetectorConfig:
    provider: str = "google"
    model: str = "gemini-3.8-flash"
    api_url: str = ""
    api_key: str = ""
    timeout: int = 180
    max_retries: int = 2
    max_objects: int = 100
    instructions: str = ""          # précisions libres de l'utilisateur
    pixel_size_text: str = ""       # ex. « 0,50 m » pour aider le modèle à estimer les tailles
    score_threshold: float = 0.0
    proxy_url: str = ""
    device: str = ""                # détecteur local : "cpu", "cuda"… (vide = automatique)

    @property
    def api(self):
        return PROVIDERS.get(self.provider, PROVIDERS["custom"])["api"]

    @property
    def base_url(self):
        url = (self.api_url or PROVIDERS.get(self.provider, {}).get("url", "")).strip()
        return url.rstrip("/")


# ---------------------------------------------------------------------- invite

def build_prompt(classes, width, height, config, box_key="bbox_2d"):
    """Consigne envoyée au modèle de vision pour une tuile."""
    if box_key == "box_2d":
        box_doc = ('"box_2d": [ymin, xmin, ymax, xmax] with integer coordinates normalized '
                   "to 0-1000 (0,0 = top-left corner, 1000,1000 = bottom-right corner)")
    else:
        box_doc = ('"bbox_2d": [xmin, ymin, xmax, ymax] with integer coordinates normalized '
                   "to 0-1000 (0,0 = top-left corner, 1000,1000 = bottom-right corner)")
    labels = ", ".join(json.dumps(c, ensure_ascii=False) for c in classes)
    gsd = (f" Ground sampling distance is about {config.pixel_size_text} per pixel, use it to "
           "judge the real size of objects.") if config.pixel_size_text else ""
    extra = f"\nAdditional instructions from the user: {config.instructions.strip()}" \
        if (config.instructions or "").strip() else ""
    return (
        "You are an expert in remote sensing and satellite/aerial image interpretation.\n"
        f"This image is a {width} x {height} pixel tile of an overhead (nadir) image.{gsd}\n"
        f"Detect every visible instance of these object categories: {labels}.\n"
        "Draw one tight bounding box per individual object (do not group several objects "
        "in one box). Include objects partly cut by the image border. Ignore shadows alone, "
        "and do not guess objects that are not clearly visible.\n"
        f"Answer ONLY with a JSON array (at most {int(config.max_objects)} elements, [] if "
        "nothing is found). Each element is an object with:\n"
        '- "label": the category exactly as written above,\n'
        f"- {box_doc},\n"
        '- "score": your confidence between 0 and 1.'
        f"{extra}"
    )


# ---------------------------------------------------------------------- HTTP

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Ne suit aucune redirection : urllib renverrait la clé API au nouvel hôte."""

    def redirect_request(self, *args, **kwargs):
        return None


def is_http_url(url):
    """Vrai pour une adresse http(s) avec un hôte (exclut file://, ftp://…)."""
    try:
        parts = urllib.parse.urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False


def urllib_post(url, headers, body, timeout, proxy_url=""):
    """POST JSON avec la bibliothèque standard. Renvoie (statut, octets)."""
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json", **headers})
    handlers = [_NoRedirect()]
    if proxy_url:
        handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(256 * 1024)
    except urllib.error.URLError as exc:
        raise ProviderError(tr("Serveur injoignable ({url}) : {reason}").format(
            url=url.split('?')[0], reason=exc.reason)) from exc
    except TimeoutError as exc:
        raise ProviderError(tr("Pas de réponse après {timeout} s ({url}).").format(
            timeout=timeout, url=url.split('?')[0])) from exc


def _error_message(status, payload, provider):
    detail = ""
    try:
        data = json.loads(payload.decode("utf-8", "replace"))
        err = data.get("error", data) if isinstance(data, dict) else data
        if isinstance(err, dict):
            detail = err.get("message") or err.get("type") or ""
        elif isinstance(err, str):
            detail = err
    except (ValueError, AttributeError):
        detail = payload[:300].decode("utf-8", "replace") if payload else ""
    label = tr(PROVIDERS.get(provider, {}).get("label", provider))
    hints = {
        400: tr("requête refusée (le modèle accepte-t-il les images ?)"),
        401: tr("clé API absente ou invalide"),
        403: tr("accès refusé (clé, droits ou région)"),
        404: tr("modèle ou adresse introuvable"),
        413: tr("image trop lourde (réduisez la taille des tuiles)"),
        429: tr("quota ou limite de débit atteint"),
    }
    if 300 <= status < 400:
        hint = tr("redirection refusée pour protéger la clé API, vérifiez l'adresse de l'API")
        detail = ""
    else:
        hint = hints.get(status, tr("erreur du serveur"))
    return tr("{label} : {hint} (HTTP {status}){detail}").format(
        label=label, hint=hint, status=status, detail=' – ' + detail if detail else '')


class VisionLanguageDetector:
    """Détection par un modèle de vision et de langage via son API HTTP."""

    def __init__(self, config, http_post=None, sleep=time.sleep):
        self.config = config
        self._http_post = http_post
        self._sleep = sleep

    # -- requêtes ---------------------------------------------------------
    def build_request(self, image_bytes, mime, prompt):
        """Renvoie (url, en-têtes, corps JSON) pour le fournisseur configuré."""
        cfg = self.config
        b64 = base64.b64encode(image_bytes).decode("ascii")
        if cfg.api == "google":
            url = f"{cfg.base_url}/models/{cfg.model}:generateContent"
            headers = {"x-goog-api-key": cfg.api_key}
            generation = {"responseMimeType": "application/json"}
            if cfg.model.startswith(("gemini-1", "gemini-2")):
                generation["temperature"] = 0.2  # Gemini 3+ : garder la valeur par défaut
            body = {
                "contents": [{"role": "user", "parts": [
                    {"inline_data": {"mime_type": mime, "data": b64}},
                    {"text": prompt}]}],
                "generationConfig": generation,
            }
        elif cfg.api == "anthropic":
            url = f"{cfg.base_url}/messages"
            headers = {"x-api-key": cfg.api_key, "anthropic-version": ANTHROPIC_VERSION}
            body = {
                "model": cfg.model,
                "max_tokens": 8192,
                "messages": [{"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}},
                    {"type": "text", "text": prompt}]}],
            }
        else:
            url = f"{cfg.base_url}/chat/completions"
            headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
            body = {
                "model": cfg.model,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}]}],
            }
            if cfg.provider == "openai":
                body["max_completion_tokens"] = 16000
            else:
                body["max_tokens"] = 8192
                body["temperature"] = 0.1
        return url, headers, body

    @staticmethod
    def response_text(api, data):
        """Extraire le texte de la réponse JSON du fournisseur."""
        try:
            if api == "google":
                candidates = data.get("candidates") or []
                if not candidates:
                    reason = (data.get("promptFeedback") or {}).get("blockReason")
                    raise ProviderError(tr("Gemini n'a renvoyé aucune réponse{reason}.").format(
                        reason=' (' + reason + ')' if reason else ''))
                parts = (candidates[0].get("content") or {}).get("parts") or []
                return "".join(p.get("text", "") for p in parts if not p.get("thought"))
            if api == "anthropic":
                return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
            message = data["choices"][0]["message"]
            content = message.get("content")
            if isinstance(content, list):
                return "".join(p.get("text", "") for p in content if isinstance(p, dict))
            return content or ""
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ProviderError(tr("Réponse inattendue du fournisseur : {data}").format(data=str(data)[:300])) from exc

    def _post(self, url, headers, body):
        cfg = self.config
        attempt = 0
        while True:
            if self._http_post is not None:
                status, payload = self._http_post(url, headers, body, cfg.timeout)
            else:
                status, payload = urllib_post(url, headers, body, cfg.timeout, cfg.proxy_url)
            if status == 200:
                if len(payload) > MAX_RESPONSE_BYTES:
                    raise ProviderError(tr("Réponse trop volumineuse."))
                try:
                    return json.loads(payload.decode("utf-8"))
                except ValueError as exc:
                    raise ProviderError(tr("Réponse illisible (JSON invalide).")) from exc
            if status in RETRYABLE_STATUS and attempt < cfg.max_retries:
                attempt += 1
                self._sleep(min(30, 2 ** attempt * 2))
                continue
            raise ProviderError(_error_message(status, payload, cfg.provider), status=status,
                                fatal=status in (400, 401, 403, 404) or 300 <= status < 400)

    # -- détection --------------------------------------------------------
    def detect(self, image_bytes, width, height, classes, mime="image/jpeg"):
        """Détecter les objets d'une tuile. Renvoie des ``Detection`` en pixels de la tuile."""
        cfg = self.config
        if PROVIDERS.get(cfg.provider, {}).get("needs_key") and not cfg.api_key:
            raise ProviderError(tr("Clé API manquante."), fatal=True)
        box_key = "box_2d" if cfg.api == "google" else "bbox_2d"
        prompt = build_prompt(classes, width, height, cfg, box_key=box_key)
        url, headers, body = self.build_request(image_bytes, mime, prompt)
        data = self._post(url, headers, body)
        text = self.response_text(cfg.api, data)
        detections = parse_detections(text, width, height, classes)
        return [d for d in detections if d.score is None or d.score >= cfg.score_threshold]


def create_detector(config, http_post=None):
    """Créer le détecteur adapté au fournisseur."""
    if config.api == "local":
        from .local_model import LocalOwlDetector
        return LocalOwlDetector(config)
    if not config.base_url:
        raise ProviderError(tr("Adresse de l'API manquante."), fatal=True)
    if not is_http_url(config.base_url):
        raise ProviderError(tr("L'adresse de l'API doit commencer par http:// ou https://."), fatal=True)
    return VisionLanguageDetector(config, http_post=http_post)
