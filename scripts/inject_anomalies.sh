#!/bin/bash
# Make the four target anomalies on this Linux machine and record their time
# ranges in a labels CSV, so that journalizer's detections can be scored.
#   1. ssh_bruteforce         : 30 ssh logins as users that do not exist
#   2. ssh_fail_then_success  : 10 wrong passwords, then a successful key login
#   3. account_create         : create and delete a test user
#   4. sudo_fail              : 3 wrong sudo passwords
#
# Run on your own test VM only.
# Needs once: sudo apt install -y openssh-server sshpass
#             ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519 && ssh-copy-id "$USER@localhost"
# Usage: bash scripts/inject_anomalies.sh [labels.csv]

labels="${1:-labels_experiment.csv}"
gap=180                                   # seconds between experiments
user="$(whoami)"
test_user="jz_testuser"

now() { date +%Y-%m-%dT%H:%M:%S; }
record() {                                # record <start> <type> <note>
    echo "$1,$(now),$2,experiment,$3" >> "$labels"
    echo "[$(now)] done: $2"
}

# Check the requirements before making any log
command -v sshpass > /dev/null || { echo "sshpass is not installed"; exit 1; }
ssh -o BatchMode=yes -o ConnectTimeout=3 "$user@localhost" true \
    || { echo "key login to $user@localhost does not work (see the header)"; exit 1; }
[ -f "$labels" ] || echo "start,end,type,source,note" > "$labels"
echo "Time zone: $(timedatectl show -p Timezone --value 2>/dev/null)"
echo "Labels   : $labels"
sudo -v || exit 1                         # ask the sudo password once (normal use, not labeled)
sleep "$gap"

start=$(now)
for i in $(seq 1 30); do
    ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=3 \
        "nouser$i@localhost" true 2> /dev/null
done
record "$start" ssh_bruteforce "30 logins as invalid users"
sleep "$gap"

start=$(now)
for i in $(seq 1 10); do
    sshpass -p "wrong-password-$i" ssh -o StrictHostKeyChecking=no \
        -o PubkeyAuthentication=no -o PreferredAuthentications=password \
        "$user@localhost" true 2> /dev/null
done
ssh -o BatchMode=yes "$user@localhost" true
record "$start" ssh_fail_then_success "10 wrong passwords then key login"
sleep "$gap"

start=$(now)
sudo useradd -M -s /usr/sbin/nologin "$test_user"
sudo userdel "$test_user"
record "$start" account_create "useradd and userdel $test_user"
sleep "$gap"

sudo -k                                   # forget the cached sudo password
start=$(now)
for i in 1 2 3; do
    echo "wrong-password-$i" | sudo -S -k true 2> /dev/null
done
record "$start" sudo_fail "3 wrong sudo passwords"

echo "All experiments finished. Labels saved in $labels"
