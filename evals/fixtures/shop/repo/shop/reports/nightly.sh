#!/bin/sh
# Nightly: fetch the sheet and keep a copy.
set -eu
python3 -m shop.reports.cli fetch "$1"
cp "spool/$1.csv" "archive/$1.csv"
