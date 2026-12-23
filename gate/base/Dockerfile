# A base version: Postgres that restores the standard, made-up data the first time it starts.
# pack.py fills the folder this is built from. The major version matches compose.e2e.yml's.
ARG POSTGRES=postgres:18
FROM ${POSTGRES}
ARG VERSION
LABEL org.semoss.factory.base-version=${VERSION}
COPY manifest.json files.tar.gz /base/
COPY db /base/db
COPY fake-llm /base/fake-llm
COPY 10-restore.sh /docker-entrypoint-initdb.d/10-restore.sh
