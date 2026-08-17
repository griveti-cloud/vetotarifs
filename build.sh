#!/usr/bin/env bash
# Script de build exécuté par Cloudflare Pages
set -e

echo "→ Installation des dépendances"
pip install -r requirements.txt

echo "→ Génération des pages ville × acte"
python3 scripts/generation.py

echo "→ Génération des pages annexes, sitemap et robots.txt"
python3 scripts/pages_annexes.py

echo "→ Terminé : $(find dist -type f | wc -l) fichiers dans dist/"
