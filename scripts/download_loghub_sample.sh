#!/bin/bash
# Download Loghub sample logs (2,000 lines each) to test loglizer/journal.py
# without a Linux machine.
# Loghub datasets are free for research or academic work: https://github.com/logpai/loghub
set -e

dest="$(dirname "$0")/../data/loghub"
mkdir -p "$dest"
for name in OpenSSH Linux; do
    curl -fsSL "https://raw.githubusercontent.com/logpai/loghub/master/$name/${name}_2k.log" \
        -o "$dest/${name}_2k.log"
    echo "saved $dest/${name}_2k.log ($(wc -l < "$dest/${name}_2k.log") lines)"
done
