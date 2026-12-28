# Official Kali image, arm64 build (native on Apple Silicon), pushed 2026-12-20.
# Kali only publishes moving tags, so the digest is the actual pin; the tag is
# informational. See README.md for how to bump it.
FROM kalilinux/kali-rolling:arm64@sha256:91697e77ff7cd219c4f326fcfdeeafc51dd2ebb266bd52d672973fcbad67c9ee

ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8

# kali-linux-headless: Kali's standard toolset without the GUI apps.
# The rest are HTB staples it does not guarantee.
RUN apt-get update \
 && apt-get -y full-upgrade \
 && apt-get -y install \
      kali-linux-headless \
      openvpn iproute2 iputils-ping dnsutils \
      ffuf gobuster feroxbuster seclists wordlists \
      netexec evil-winrm bloodhound.py chisel \
      gdb python3-pip python3-venv \
      tmux vim less man-db \
 && if [ -f /usr/share/wordlists/rockyou.txt.gz ]; then gunzip /usr/share/wordlists/rockyou.txt.gz; fi \
 && apt-get clean \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /shared
CMD ["sleep", "infinity"]
