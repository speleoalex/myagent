# MyAgent in a container: an alternative for trying it out, or for a setup that
# needs the isolation. The native install (./install.sh) stays the reference.
# How to run it: docs/INSTALL.md#docker.
FROM python:3.12-slim-trixie

# What the tools shell out to. chromium is the real Debian package (Ubuntu's is
# a snap shim that does not run in a container). The two font packages because
# with none installed it renders write_pdf and the screenshots as empty boxes:
# they cover Latin, Greek, Cyrillic and emoji, other scripts need their own.
# tini runs as PID 1: it reaps the processes Chromium leaves behind and passes
# SIGTERM on, which a Python PID 1 does not do for its grandchildren.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        nodejs npm chromium fonts-liberation fonts-noto-color-emoji \
        poppler-utils tesseract-ocr pandoc ffmpeg tini tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 myagent \
 && install -d -o myagent -g myagent /opt/myagent /home/myagent/myagent

# Unprivileged, like the native service account: the agents' shell and file
# tools get this user's rights inside the container, not root's. It owns the
# code because plugins install their requirements into the venv.
USER myagent
WORKDIR /opt/myagent
COPY --chown=myagent:myagent . .

# The one installer, in its in-place mode: venv, Python and npm dependencies,
# no service. With no terminal it asks nothing and downloads no model.
RUN ./install.sh --dev && rm -rf /home/myagent/.npm /home/myagent/.cache

# Every piece of state (config, sessions, user tools, workspace) lives here.
# The code must stay outside: a volume keeps what it was first filled with, so
# code inside it would never be updated by a newer image.
VOLUME /home/myagent/myagent
EXPOSE 8888
ENTRYPOINT ["tini", "--"]
CMD ["server/.venv/bin/python", "server/main.py"]
