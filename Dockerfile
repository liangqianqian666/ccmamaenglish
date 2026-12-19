# Production image for the ccmamaenglish LiveKit agent worker.
# Build context: repo root. Secrets are injected at runtime via compose env_file.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Optional: pass --build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
ARG PIP_INDEX_URL=
ARG PIP_TRUSTED_HOST=
# Optional Debian mirror override for networks where deb.debian.org is slow.
ARG APT_MIRROR=deb.debian.org

# onnxruntime (Silero VAD) needs libgomp1 on Debian slim.
# Force IPv4: apt's HTTP method can stall on IPv6-only paths in build containers.
RUN sed -i "s|deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::ForceIPv4=true update \
    && apt-get -o Acquire::ForceIPv4=true install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system --gid 10001 ccmama \
    && useradd --system --uid 10001 --gid ccmama \
       --home-dir /home/ccmama --shell /usr/sbin/nologin ccmama

WORKDIR /app
# Install third-party dependencies in their own layer so code edits stay cached.
COPY pyproject.toml ./
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']))" > /tmp/requirements.txt \
    && pip install -r /tmp/requirements.txt \
    && rm -f /tmp/requirements.txt
COPY src ./src
RUN pip install --no-deps . && rm -rf /app/src

COPY deploy/healthcheck.py /usr/local/bin/cc-healthcheck
RUN chmod 0755 /usr/local/bin/cc-healthcheck

USER ccmama

HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD ["python", "/usr/local/bin/cc-healthcheck"]

CMD ["cc-agent", "start"]
