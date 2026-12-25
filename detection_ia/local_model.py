"""Détecteur local à vocabulaire ouvert : OWLv2 / OWL-ViT via Hugging Face ``transformers``.

Fonctionne hors ligne une fois le modèle téléchargé (cache Hugging Face). Nécessite
les paquets Python ``transformers``, ``torch`` et ``Pillow`` dans l'environnement
Python de QGIS (voir le README). Les classes sont traduites en anglais quand une
traduction est connue, car ces modèles ne comprennent que l'anglais.
"""

import io
import threading

from .core import Detection, to_english
from .i18n import N_, tr
from .providers import ProviderError

_PIPELINES = {}
_LOCK = threading.Lock()

INSTALL_HELP = (
    N_("Le détecteur local nécessite les paquets Python « transformers », « torch » et "
       "« Pillow » dans le Python de QGIS. Par exemple, depuis la console OSGeo4W (Windows) "
       "ou un terminal : python -m pip install --user transformers torch pillow")
)


def _load_pipeline(model, device):
    key = (model, device)
    with _LOCK:
        if key not in _PIPELINES:
            try:
                from transformers import pipeline
            except ImportError as exc:
                raise ProviderError(tr(INSTALL_HELP), fatal=True) from exc
            kwargs = {"model": model}
            if device:
                kwargs["device"] = device
            else:
                try:
                    import torch
                    if torch.cuda.is_available():
                        kwargs["device"] = 0
                except ImportError as exc:
                    raise ProviderError(tr(INSTALL_HELP), fatal=True) from exc
            try:
                _PIPELINES[key] = pipeline("zero-shot-object-detection", **kwargs)
            except Exception as exc:  # noqa: BLE001 - téléchargement, modèle inconnu…
                raise ProviderError(tr("Impossible de charger le modèle « {model} » : {exc}").format(
                    model=model, exc=exc), fatal=True) from exc
        return _PIPELINES[key]


class LocalOwlDetector:
    def __init__(self, config, pipeline_factory=None):
        self.config = config
        self._factory = pipeline_factory or _load_pipeline

    def detect(self, image_bytes, width, height, classes, mime="image/jpeg"):
        try:
            from PIL import Image
        except ImportError as exc:
            raise ProviderError(tr(INSTALL_HELP), fatal=True) from exc
        pipe = self._factory(self.config.model, self.config.device)
        queries = {}
        for cls in classes:
            queries.setdefault(f"a satellite photo of {to_english(cls)}", cls)
        image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        threshold = max(0.01, float(self.config.score_threshold or 0.1))
        results = pipe(image, candidate_labels=list(queries), threshold=threshold)
        detections = []
        sx = width / float(image.width)
        sy = height / float(image.height)
        for r in results[: int(self.config.max_objects) * 3]:
            box = r.get("box") or {}
            try:
                b = (float(box["xmin"]) * sx, float(box["ymin"]) * sy,
                     float(box["xmax"]) * sx, float(box["ymax"]) * sy)
            except (KeyError, TypeError, ValueError):
                continue
            if b[2] - b[0] < 1 or b[3] - b[1] < 1:
                continue
            label = r.get("label", "")
            detections.append(Detection(label=queries.get(label, label), box=b,
                                        score=float(r.get("score", 0.0)), raw_label=label))
        return detections
