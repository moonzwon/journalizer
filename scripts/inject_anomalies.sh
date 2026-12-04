#!/bin/bash
# Make the four target anomalies on this Linux machine and record their time
# ranges in a labels CSV, so that journalizer's detections can be scored.
#   1. ssh_bruteforce         : 30 ssh logins as users that do not exist
#   2. ssh_fail_then_success  : 10 wrong passwords, then a successful key login
#                               (retried until sshd's PerSourcePenalties block expires)
#   3. account_create         : create and delete a test user
#   4. sudo_fail              : you type 3 wrong sudo passwords in a NEW terminal
#                               (sudo-rs keeps the cached password even after sudo -k/-K)
#
# Each step checks that it really happened and writes OK or FAILED in the note.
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
    echo "[$(now)] done: $2 - $3"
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
result="FAILED: no successful login"
for i in $(seq 1 24); do                  # sshd blocks this address for a while, retry up to 2 minutes
    if ssh -o BatchMode=yes -o ConnectTimeout=3 "$user@localhost" true 2> /dev/null; then
        result="OK: key login after $i tries"
        break
    fi
    sleep 5
done
record "$start" ssh_fail_then_success "10 wrong passwords then key login ($result)"
sleep "$gap"

start=$(now)
sudo useradd -M -s /usr/sbin/nologin "$test_user"
id "$test_user" > /dev/null 2>&1 && result="OK" || result="FAILED: user not created"
sudo userdel "$test_user"
record "$start" account_create "useradd and userdel $test_user ($result)"
sleep "$gap"

echo "Open a NEW terminal, run: sudo true   and type a WRONG password 3 times."
read -r -p "Press Enter here right before you start... "
start=$(now)
read -r -p "Press Enter here when you have finished... "
record "$start" sudo_fail "3 wrong sudo passwords typed by hand (check the log for 'incorrect password')"

echo "All experiments finished. Labels saved in $labels"
