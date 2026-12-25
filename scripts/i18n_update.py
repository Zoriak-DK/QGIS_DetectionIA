#!/usr/bin/env python3
"""Mettre à jour les traductions de l'interface.

1. Extrait les textes marqués ``tr("…")`` et ``N_("…")`` dans le code du plugin.
2. Met à jour ``detection_ia/i18n/detection_ia_<langue>.ts`` en gardant les traductions existantes
   (les nouveaux textes sont marqués « unfinished », les textes disparus sont retirés).
3. Compile le fichier ``.qm`` si ``lrelease`` est installé (paquet qttools5-dev-tools).

Utilisation : python scripts/i18n_update.py [--lang en] [--check]
``--check`` échoue si un texte n'est pas traduit ou si les valeurs insérées (``{nom}``)
diffèrent entre le texte et sa traduction.
"""

import argparse
import ast
import os
import re
import shutil
import subprocess  # nosec B404 - lrelease, arguments fixes
import sys
import xml.etree.ElementTree as ET  # nosec B405 - fichiers .ts du dépôt

PLUGIN = "detection_ia"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, PLUGIN)
I18N = os.path.join(SRC, "i18n")
FIELD = re.compile(r"\{[^{}]*\}")


def extract():
    """{texte: [(fichier, ligne), ...]} dans l'ordre du code."""
    found = {}
    for folder, dirs, files in os.walk(SRC):
        dirs.sort()
        for name in sorted(files):
            if not name.endswith(".py") or name == "i18n.py":
                continue
            path = os.path.join(folder, name)
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read())
            calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and n.args
                     and getattr(n.func, "id", None) in ("tr", "N_")]
            for call in sorted(calls, key=lambda n: (n.lineno, n.col_offset)):
                arg = call.args[0]
                if isinstance(arg, ast.JoinedStr):
                    raise SystemExit(f"{path}:{call.lineno} : tr(f\"…\") n'est pas traduisible, utiliser .format()")
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    where = os.path.relpath(path, I18N).replace(os.sep, "/")
                    found.setdefault(arg.value, []).append((where, call.lineno))
    return found


def ts_path(lang):
    return os.path.join(I18N, f"{PLUGIN}_{lang}.ts")


def read_ts(path):
    """Traductions terminées : {texte: traduction}."""
    if not os.path.exists(path):
        return {}
    result = {}
    for message in ET.parse(path).getroot().iter("message"):  # nosec B314 - fichier du dépôt
        translation = message.find("translation")
        if translation is not None and translation.text and translation.get("type") is None:
            result[message.findtext("source")] = translation.text
    return result


def write_ts(path, lang, strings, translations):
    root = ET.Element("TS", version="2.1", language=lang, sourcelanguage="fr")
    context = ET.SubElement(root, "context")
    ET.SubElement(context, "name").text = PLUGIN
    for text, places in strings.items():
        message = ET.SubElement(context, "message")
        for filename, line in places:
            ET.SubElement(message, "location", filename=filename, line=str(line))
        ET.SubElement(message, "source").text = text
        node = ET.SubElement(message, "translation")
        if text in translations:
            node.text = translations[text]
        else:
            node.set("type", "unfinished")
    ET.indent(root)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n')
        handle.write(ET.tostring(root, encoding="unicode") + "\n")


def problems(strings, translations):
    """Textes non traduits, puis textes dont les valeurs insérées ne correspondent pas."""
    missing = [t for t in strings if t not in translations]
    fields = [t for t in strings if t in translations
              and sorted(FIELD.findall(t)) != sorted(FIELD.findall(translations[t]))]
    return missing, fields


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lang", default="en")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    os.makedirs(I18N, exist_ok=True)
    path = ts_path(args.lang)
    strings, translations = extract(), read_ts(path)
    write_ts(path, args.lang, strings, translations)
    missing, fields = problems(strings, translations)
    print(f"{len(strings)} textes, {len(missing)} non traduits, {len(fields)} valeurs insérées incohérentes")
    for text in missing:
        print(f"  non traduit : {text[:90]!r}")
    for text in fields:
        print(f"  valeurs insérées : {text[:90]!r}")

    lrelease = shutil.which("lrelease") or shutil.which("lrelease-qt6") or shutil.which("pyside6-lrelease")
    if lrelease:
        subprocess.run([lrelease, "-silent", path], check=True)  # nosec B603
    else:
        print("lrelease introuvable : le fichier .qm n'a pas été recompilé.")
    if args.check and (missing or fields):
        sys.exit(1)


if __name__ == "__main__":
    main()
