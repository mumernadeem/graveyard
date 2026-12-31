# docker build -t graveyard .
# docker run --rm -v "$PWD:/project" graveyard check --k8s-dir k8s/
FROM ghcr.io/aquasecurity/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36 AS trivy

FROM docker.io/library/python:3.14.11-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0
LABEL org.opencontainers.image.source=https://github.com/mumernadeem/graveyard
# Git is needed for the rule blast_radius. The project folder belongs to another user.
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory /project
COPY --from=trivy /usr/local/bin/trivy /usr/local/bin/trivy
COPY pyproject.toml README.md LICENSE /src/
COPY src /src/src
RUN pip install --no-cache-dir --disable-pip-version-check /src && rm -r /src
WORKDIR /project
ENTRYPOINT ["graveyard"]
CMD ["--help"]
