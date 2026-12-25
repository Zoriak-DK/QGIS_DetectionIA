"""Calculs sans dépendance à QGIS : découpage en tuiles, lecture des réponses de l'IA,
conversion des boîtes en coordonnées carte et fusion des doublons.

Conventions :
- les boîtes « pixel » sont (x1, y1, x2, y2), origine en haut à gauche, x vers la droite ;
- les boîtes « carte » sont (xmin, ymin, xmax, ymax) dans le SCR de rendu.
"""

import json
import math
import re
import unicodedata
from dataclasses import dataclass, field

from .i18n import tr

#: Échelle des coordonnées normalisées demandées aux modèles (0 à 1000).
NORM = 1000.0


# ---------------------------------------------------------------------- tuiles

@dataclass
class Tile:
    """Une tuile de l'image : position en pixels dans la zone et emprise carte."""

    index: int
    col: int          # décalage en pixels depuis le bord gauche de la zone
    row: int          # décalage en pixels depuis le bord haut de la zone
    width: int
    height: int
    xmin: float       # emprise carte
    ymax: float
    pixel_size: float
    # Bords de la tuile qui sont intérieurs à la zone (donc partagés avec une voisine)
    inner_left: bool = False
    inner_top: bool = False
    inner_right: bool = False
    inner_bottom: bool = False

    @property
    def xmax(self):
        return self.xmin + self.width * self.pixel_size

    @property
    def ymin(self):
        return self.ymax - self.height * self.pixel_size

    def extent(self):
        return (self.xmin, self.ymin, self.xmax, self.ymax)

    def pixel_box_to_map(self, box):
        """(x1, y1, x2, y2) en pixels de la tuile -> (xmin, ymin, xmax, ymax) carte."""
        x1, y1, x2, y2 = box
        p = self.pixel_size
        return (self.xmin + x1 * p, self.ymax - y2 * p, self.xmin + x2 * p, self.ymax - y1 * p)

    def touches_inner_edge(self, box, margin=2.0):
        """Vrai si la boîte touche un bord partagé avec une autre tuile (objet peut-être coupé)."""
        x1, y1, x2, y2 = box
        return ((self.inner_left and x1 <= margin)
                or (self.inner_top and y1 <= margin)
                or (self.inner_right and x2 >= self.width - margin)
                or (self.inner_bottom and y2 >= self.height - margin))


def _starts(total, size, step):
    if total <= size:
        return [0]
    starts = list(range(0, total - size, step))
    starts.append(total - size)
    return sorted(set(starts))


def zone_pixel_size(extent, pixel_size):
    """Dimensions en pixels (largeur, hauteur) de l'emprise rendue à la taille de pixel donnée."""
    xmin, ymin, xmax, ymax = extent
    if pixel_size <= 0:
        raise ValueError(tr("La taille du pixel doit être positive."))
    width = max(1, int(math.ceil((xmax - xmin) / pixel_size - 1e-9)))
    height = max(1, int(math.ceil((ymax - ymin) / pixel_size - 1e-9)))
    return width, height


def plan_tiles(extent, pixel_size, tile_size=1024, overlap=0.15):
    """Découper l'emprise (xmin, ymin, xmax, ymax) en tuiles carrées qui se chevauchent.

    ``overlap`` est la fraction de recouvrement entre tuiles voisines (0 à 0,5) : un
    objet coupé par le bord d'une tuile est vu en entier dans la voisine.
    """
    if tile_size < 64:
        raise ValueError(tr("Les tuiles doivent faire au moins 64 pixels."))
    overlap = min(max(float(overlap), 0.0), 0.5)
    xmin, _ymin, _xmax, ymax = extent
    width, height = zone_pixel_size(extent, pixel_size)
    step = max(1, int(round(tile_size * (1.0 - overlap))))
    cols = _starts(width, tile_size, step)
    rows = _starts(height, tile_size, step)
    tiles = []
    for r in rows:
        for c in cols:
            w = min(tile_size, width - c)
            h = min(tile_size, height - r)
            tiles.append(Tile(
                index=len(tiles), col=c, row=r, width=w, height=h,
                xmin=xmin + c * pixel_size, ymax=ymax - r * pixel_size, pixel_size=pixel_size,
                inner_left=c > 0, inner_top=r > 0,
                inner_right=c + w < width, inner_bottom=r + h < height))
    return tiles


# ---------------------------------------------------------------------- classes

def parse_classes(text):
    """« avions, bateaux ; véhicules » -> ["avions", "bateaux", "véhicules"] (sans doublon)."""
    result, seen = [], set()
    for part in re.split(r"[,;\n]+", text or ""):
        label = " ".join(part.split())
        key = normalize_label(label)
        if label and key not in seen:
            seen.add(key)
            result.append(label)
    return result


def normalize_label(text):
    """Minuscules, sans accents ni pluriel simple : « Véhicules » -> « vehicule »."""
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    words = []
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if len(word) > 3 and word.endswith(("s", "x")) and not word.endswith("ss"):
            word = word[:-1]
        words.append(word)
    return " ".join(words)


#: Équivalences français -> anglais pour les modèles qui ne comprennent que l'anglais
#: (détecteur local) et pour rapprocher une réponse en anglais de la classe demandée.
TRANSLATIONS = {
    "avion": "airplane", "aeronef": "aircraft", "helicoptere": "helicopter",
    "bateau": "boat", "navire": "ship", "voilier": "sailboat", "porte conteneur": "container ship",
    "vehicule": "vehicle", "voiture": "car", "camion": "truck", "bu": "bus", "autobu": "bus",
    "moto": "motorcycle", "tracteur": "tractor", "train": "train", "wagon": "train car",
    "batiment": "building", "maison": "house", "piscine": "swimming pool",
    "reservoir": "storage tank", "cuve": "storage tank", "conteneur": "shipping container",
    "eolienne": "wind turbine", "panneau solaire": "solar panel", "pont": "bridge",
    "arbre": "tree", "terrain de sport": "sports field", "court de tenni": "tennis court",
    "piste": "runway", "grue": "crane", "char": "tank", "blinde": "armored vehicle",
}


def to_english(label):
    """Traduction anglaise d'une classe si elle est connue, sinon la classe telle quelle."""
    return TRANSLATIONS.get(normalize_label(label), label)


def match_class(label, classes):
    """Rattacher l'étiquette renvoyée par l'IA à l'une des classes demandées.

    Renvoie la classe demandée correspondante, ou l'étiquette telle quelle.
    """
    key = normalize_label(label)
    if not key:
        return classes[0] if len(classes) == 1 else tr("objet")
    keys = [(c, normalize_label(c), normalize_label(to_english(c))) for c in classes]
    for cls, k, en in keys:
        if key in (k, en):
            return cls
    for cls, k, en in keys:
        if k and (k in key or key in k):
            return cls
        if en and (en in key or key in en):
            return cls
    return str(label).strip()


# ---------------------------------------------------------------------- réponses

class ResponseError(ValueError):
    """La réponse du modèle ne contient pas de JSON exploitable."""


def extract_json(text):
    """Extraire la première valeur JSON (liste ou objet) d'un texte de modèle."""
    if isinstance(text, (list, dict)):
        return text
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "[{":
            try:
                value, _end = decoder.raw_decode(text[i:])
                return value
            except ValueError:
                continue
    if not text or text.lower() in ("none", "aucun", "[]"):
        return []
    raise ResponseError(tr("Réponse sans JSON exploitable : {v!r}").format(v=text[:200]))


def _items(data):
    if isinstance(data, dict):
        for key in ("detections", "objects", "objets", "results", "boxes", "items"):
            if isinstance(data.get(key), list):
                return data[key]
        return [data] if any(k in data for k in ("box_2d", "bbox_2d", "bbox", "box")) else []
    if isinstance(data, list):
        return data
    return []


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


@dataclass
class Detection:
    label: str                      # classe demandée correspondante
    box: tuple                      # boîte pixel (dans la tuile) ou carte selon l'étape
    score: float = None             # confiance 0-1 si fournie
    raw_label: str = ""             # étiquette renvoyée par le modèle
    tile: int = -1
    truncated: bool = False         # touche un bord partagé avec une autre tuile
    extra: dict = field(default_factory=dict)


def parse_detections(text, width, height, classes):
    """Lire la réponse JSON d'un modèle de vision et renvoyer des détections en pixels.

    Formats acceptés pour chaque objet :
    - ``"box_2d": [ymin, xmin, ymax, xmax]`` normalisé 0-1000 (convention Gemini) ;
    - ``"bbox_2d"`` / ``"bbox"`` / ``"box"`` : ``[xmin, ymin, xmax, ymax]`` normalisé 0-1000
      (convention Qwen-VL, demandée aux autres modèles) ;
    - ``"x_min"``, ``"y_min"``, ``"x_max"``, ``"y_max"`` normalisés 0-1000.
    """
    detections = []
    for item in _items(extract_json(text)):
        if not isinstance(item, dict):
            continue
        coords = None
        if isinstance(item.get("box_2d"), (list, tuple)) and len(item["box_2d"]) == 4:
            ymin, xmin, ymax, xmax = item["box_2d"]
            coords = (xmin, ymin, xmax, ymax)
        else:
            for key in ("bbox_2d", "bbox", "box"):
                value = item.get(key)
                if isinstance(value, (list, tuple)) and len(value) == 4:
                    coords = tuple(value)
                    break
                if isinstance(value, dict):
                    item = {**item, **value}
            if coords is None and all(k in item for k in ("x_min", "y_min", "x_max", "y_max")):
                coords = (item["x_min"], item["y_min"], item["x_max"], item["y_max"])
        if coords is None:
            continue
        coords = [_number(v) for v in coords]
        if any(v is None for v in coords):
            continue
        x1, y1, x2, y2 = (min(max(v, 0.0), NORM) for v in coords)
        x1, x2 = sorted((x1, x2))
        y1, y2 = sorted((y1, y2))
        box = (x1 / NORM * width, y1 / NORM * height, x2 / NORM * width, y2 / NORM * height)
        if box[2] - box[0] < 1 or box[3] - box[1] < 1:
            continue
        raw = str(item.get("label") or item.get("class") or item.get("classe") or item.get("name") or "")
        score = _number(item.get("score", item.get("confidence")))
        if score is not None:
            score = score / 100.0 if 1.0 < score <= 100.0 else score
            score = min(max(score, 0.0), 1.0)
        detections.append(Detection(label=match_class(raw, classes), box=box, score=score, raw_label=raw))
    return detections


# ---------------------------------------------------------------------- fusion

def box_area(b):
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def intersection(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def iou(a, b):
    inter = intersection(a, b)
    union = box_area(a) + box_area(b) - inter
    return inter / union if union > 0 else 0.0


def merge_detections(detections, iou_threshold=0.5, containment_threshold=0.8):
    """Supprimer les doublons d'une même classe (boîtes en coordonnées carte).

    Deux boîtes sont des doublons si leur IoU dépasse ``iou_threshold`` ou si la plus
    petite est contenue à plus de ``containment_threshold`` dans l'autre (objet coupé
    au bord d'une tuile et vu en entier dans la voisine). On garde de préférence une
    boîte qui ne touche pas un bord de tuile, puis la plus confiante, puis la plus grande.
    """
    def rank(d):
        return (not d.truncated, d.score if d.score is not None else 0.5, box_area(d.box))

    kept = []
    for det in sorted(detections, key=rank, reverse=True):
        duplicate = False
        for other in kept:
            if normalize_label(other.label) != normalize_label(det.label):
                continue
            inter = intersection(det.box, other.box)
            if not inter:
                continue
            smaller = min(box_area(det.box), box_area(other.box))
            if iou(det.box, other.box) >= iou_threshold or (smaller and inter / smaller >= containment_threshold):
                duplicate = True
                break
        if not duplicate:
            kept.append(det)
    return kept


def detections_to_map(tile, detections):
    """Convertir les détections d'une tuile (pixels) en coordonnées carte."""
    result = []
    for d in detections:
        result.append(Detection(
            label=d.label, box=tile.pixel_box_to_map(d.box), score=d.score, raw_label=d.raw_label,
            tile=tile.index, truncated=tile.touches_inner_edge(d.box), extra=dict(d.extra)))
    return result
