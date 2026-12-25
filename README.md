# Détection IA pour QGIS

*[English description](#english)*

Plugin QGIS qui **détecte des objets sur une image satellite ou aérienne grâce à l'IA** : avions, bateaux, véhicules, ou tout objet décrit en texte libre (« éoliennes », « piscines », « conteneurs »…). Vous dessinez la zone à analyser, l'IA examine l'image et le plugin crée une **couche de polygones** autour de chaque objet trouvé.

Compatible QGIS 3.34 et suivants, y compris QGIS 4 (Qt6). L'interface suit la langue de QGIS : en français si QGIS est en français, en anglais pour toutes les autres langues.

## English

**Détection IA** (AI Detection) is a QGIS plugin that **detects objects in satellite or aerial imagery using AI**: aircraft, boats, vehicles, or anything you describe in free text ("wind turbines", "swimming pools", "containers"…). Draw the area to analyse, and the plugin creates a polygon layer with one rectangle per detected object, including its class, confidence score, length and width.

- **Any raster layer**: GeoTIFF, orthophoto, or XYZ/WMS basemap
- **Choice of models**: Google Gemini (recommended), Anthropic Claude, OpenAI, Mistral AI, local models with Ollama, any OpenAI-compatible server, or the offline OWLv2 detector
- **Large areas**: the image is split into overlapping tiles analysed in the background, and duplicates at tile edges are merged

**Requirements**: QGIS 3.34 or later, including QGIS 4. Online models need an API key, which is stored encrypted in the QGIS authentication database.

**Installation**: download the `Detection_IA_v…` artifact from the latest successful run in the **Actions** tab, then in QGIS open **Plugins › Manage and Install Plugins › Install from ZIP**. The plugin is then in **Raster › AI detection**.

**Privacy**: online models receive the image of the area you analyse. Use Ollama or the local detector for sensitive imagery.

The interface follows the QGIS language: French if QGIS is in French, English otherwise. The detailed documentation below is in French. License: GPL v2 or later.

## Dans QGIS

Menu **Raster › Détection IA › Détecter des objets par IA…** (ou le bouton de la barre d'outils).

1. **Image** : choisissez la couche raster (GeoTIFF, orthophoto, image satellite, ou un fond XYZ/WMS comme une imagerie satellite en ligne). L'image est utilisée telle qu'elle est affichée (style compris).
2. **Zone** : dessinez un rectangle (cliquer-glisser) ou un polygone (clic gauche pour chaque sommet, clic droit ou Entrée pour terminer), ou prenez la vue courante ou l'image entière. Avec un polygone, seuls les objets dont le centre est à l'intérieur sont gardés.
3. **Objets à détecter** : écrivez-les en texte libre, séparés par des virgules (« avions, bateaux, véhicules »), ou utilisez les boutons de raccourci. Un champ facultatif permet de donner des précisions à l'IA (« uniquement les avions de ligne », « y compris les bateaux à quai »).
4. **Modèle d'IA** : fournisseur, modèle et clé API (voir ci-dessous). La clé est enregistrée chiffrée dans la base d'authentification de QGIS (mot de passe principal).
5. **Réglages** :
   - **Taille du pixel** de l'image envoyée à l'IA. Le bouton « Native » reprend la résolution de la couche (ou celle de la vue pour un fond XYZ/WMS). Plus le pixel est petit, plus les petits objets sont visibles, mais plus il y a de tuiles à analyser. Repères : 0,3 à 0,5 m pour des voitures, 1 m pour des avions ou des bateaux de plaisance, 2 à 5 m pour des navires ;
   - **Taille des tuiles** (1024 px par défaut) et **recouvrement** (15 %) : la zone est découpée en tuiles analysées une par une ; un objet coupé par un bord est vu en entier dans la tuile voisine et les doublons sont fusionnés ;
   - **Confiance minimale** (0,3 par défaut).
6. **Détecter** : les tuiles sont préparées puis envoyées à l'IA en arrière-plan (QGIS reste utilisable ; bouton « Arrêter »). Les tuiles uniformes (zone vide) ne sont pas envoyées.

Le résultat est une couche temporaire « Détections IA – … » ajoutée au projet, avec un rectangle par objet et les champs :

| Champ | Contenu |
|---|---|
| `classe` | objet demandé correspondant (« avions »…) |
| `score` | confiance de 0 à 1 (si le modèle la donne) |
| `etiquette_ia` | étiquette renvoyée par le modèle |
| `longueur`, `largeur` | côtés du rectangle, en unités de la carte |
| `fournisseur`, `modele`, `image`, `date` | traçabilité |

Les couleurs sont attribuées par classe. Enregistrez la couche (clic droit › Rendre permanent) pour la conserver. Les erreurs éventuelles sont détaillées dans le journal des messages, onglet « Détection IA ».

Le SCR du projet doit de préférence être projeté (en mètres) : la taille du pixel et les dimensions des objets sont alors en mètres, et la résolution est transmise au modèle pour l'aider à juger la taille des objets.

## Modèles d'IA

| Fournisseur | Modèles proposés | Clé | Remarques |
|---|---|---|---|
| **Google Gemini** (recommandé) | gemini-3.8-flash, gemini-3.6-flash, gemini-3.1-pro-preview… | [AI Studio](https://aistudio.google.com/apikey) | Entraîné à renvoyer des boîtes englobantes : le plus précis des modèles en ligne. |
| Anthropic Claude | claude-opus-5-5, claude-sonnet-5-5, claude-haiku-5-5 | [console Anthropic](https://console.anthropic.com/) | |
| OpenAI | gpt-6.2-astra, gpt-6.2-sol, gpt-6-luna | [plateforme OpenAI](https://platform.openai.com/api-keys) | |
| Mistral AI | mistral-medium-latest, pixtral-large-latest… | [console Mistral](https://console.mistral.ai/) | |
| **Ollama** (local) | qwen3-vl:8b, qwen3-vl:32b… | aucune | Gratuit et hors ligne : installez [Ollama](https://ollama.com) puis `ollama pull qwen3-vl:8b`. |
| Personnalisé | au choix | facultative | Tout serveur compatible OpenAI (LM Studio, vLLM…) avec un modèle de vision. |
| **Détecteur local OWLv2** | google/owlv2-base-patch16-ensemble… | aucune | Détecteur spécialisé à vocabulaire ouvert, hors ligne, voir ci-dessous. |

Le nom du modèle est modifiable : saisissez tout autre modèle de vision du fournisseur. Chaque tuile fait l'objet d'une requête : surveillez le nombre de tuiles indiqué avant de lancer une grande zone avec un modèle payant.

Avec les modèles en ligne, l'image de la zone est envoyée au fournisseur. Pour des images sensibles, utilisez Ollama ou le détecteur local.

### Détecteur local OWLv2

Il nécessite les paquets Python `transformers`, `torch` et `Pillow` dans le Python de QGIS, par exemple depuis l'invite OSGeo4W (Windows) ou un terminal :

```
python -m pip install --user transformers torch pillow
```

Le modèle est téléchargé depuis Hugging Face au premier usage, puis fonctionne hors ligne (carte graphique NVIDIA utilisée si elle est disponible). OWLv2 ne comprend que l'anglais : les objets courants sont traduits automatiquement (avion → airplane, bateau → boat, véhicule → vehicle…) ; pour les autres, écrivez-les directement en anglais.

## Conseils

- Une résolution adaptée compte plus que le modèle : un objet doit couvrir au moins une dizaine de pixels.
- Des tuiles plus petites (512 px) améliorent la détection des petits objets nombreux avec les modèles en ligne, au prix de davantage de requêtes.
- Les modèles de vision généralistes peuvent oublier des objets dans les scènes très denses (parkings, ports) : réduisez la taille des tuiles ou découpez la zone.

## Installation

Téléchargez le ZIP produit par GitHub Actions (onglet **Actions**, dernière exécution réussie, section *Artifacts*, fichier `Detection_IA_v….zip`), puis dans QGIS : **Extensions › Installer/Gérer les extensions › Installer depuis un ZIP**.

Sur Mac, Safari décompresse automatiquement les ZIP téléchargés : vous obtenez alors un dossier `detection_ia` au lieu du ZIP. Dans ce cas, copiez ce dossier dans le dossier des extensions (voir ci-dessous), ou décochez *Ouvrir automatiquement les fichiers fiables* dans *Safari › Réglages › Général* et téléchargez à nouveau.

Ou copiez le dossier `detection_ia` dans le dossier des extensions de votre profil QGIS (`…/profiles/default/python/plugins/`).

## Développement

```
detection_ia/          le plugin
  plugin.py            menu et barre d'outils
  dialog.py            fenêtre principale
  map_tools.py         saisie de la zone (rectangle, polygone)
  engine.py            rendu des tuiles, tâche de fond, couche de résultats (QGIS)
  core.py              tuiles, lecture des réponses, fusion des doublons (sans QGIS)
  providers.py         fournisseurs d'IA et requêtes HTTP (sans QGIS)
  local_model.py       détecteur local OWLv2 (transformers)
  settings.py          réglages et clés API chiffrées
tests/                 tests pytest
```

Tests : `python3 -m pytest tests` (les tests d'intégration utilisent le vrai QGIS s'il est installé, sinon ils sont ignorés). GitHub Actions lance les tests sous QGIS 3.34 (Ubuntu 24.04) et QGIS 4 (image Docker `qgis/qgis:stable`), puis construit le ZIP du plugin.

Les textes sont écrits en français dans le code, avec `tr("…")`, et traduits dans `detection_ia/i18n/`. Après avoir modifié un texte, lancez `python3 scripts/i18n_update.py` (il demande l'outil Qt `lrelease`), complétez les traductions signalées dans le fichier `.ts`, puis relancez-le. Un test échoue s'il en manque une.

## Licence

GPL v2 ou ultérieure (voir `LICENSE`).
