#!/usr/bin/env bash
# The free programs some tests need, for scanned pages and office files, on a Mac or on Linux.
set -eu
if [ "$(uname)" = Darwin ]; then
  brew install --quiet tesseract poppler
  brew install --quiet --cask libreoffice
else
  sudo apt-get update -qq
  sudo apt-get install -y -qq --no-install-recommends tesseract-ocr poppler-utils libreoffice-calc libreoffice-writer libreoffice-impress
fi
