# Journal des modifications

## 1.0.2

- Adresse de contact dans les métadonnées, en vue de la publication sur plugins.qgis.org.

## 1.0.1

- Le ZIP téléchargé depuis GitHub Actions est directement le plugin (il était emballé dans un second ZIP que QGIS ne reconnaissait pas).

## 1.0.0

Première version :

- choix d'une couche raster (GeoTIFF, orthophoto, fond XYZ/WMS…) et de la zone à analyser
  (rectangle, polygone, vue courante, image entière) ;
- objets à détecter en texte libre (vocabulaire ouvert), avec raccourcis (avions, bateaux,
  véhicules…) et précisions facultatives pour l'IA ;
- découpage en tuiles qui se chevauchent, fusion des doublons aux bords des tuiles ;
- fournisseurs : Google Gemini, Anthropic Claude, OpenAI, Mistral AI, Ollama (Qwen3-VL),
  serveur compatible OpenAI, détecteur local OWLv2 (transformers) ;
- couche de polygones stylée par classe : classe, confiance, longueur, largeur, modèle, date ;
- clés API chiffrées dans la base d'authentification de QGIS ;
- compatible QGIS 3.34 et QGIS 4 (Qt6).
