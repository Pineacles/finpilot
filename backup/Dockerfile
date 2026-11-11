# syntax=docker/dockerfile:1
# Same Postgres major as the database service, so pg_dump matches the server.
FROM postgres:17-alpine@sha256:e5d2edd28b1f8d40a0a6c0c9cdc545b19b56a0d5d88f94bc11a97d970d4700d0

RUN apk add --no-cache age

COPY --chmod=0755 pg_backup.sh /usr/local/bin/pg_backup.sh

# /backups is created with the postgres user as owner: a named volume mounted there inherits
# that on first creation, so the container runs unprivileged and can still write.
RUN mkdir -p /backups && chown postgres:postgres /backups
USER postgres

ENV BACKUP_DIR=/backups
VOLUME ["/backups"]

HEALTHCHECK --interval=5m --timeout=10s --start-period=30s --retries=2 \
    CMD ["/usr/local/bin/pg_backup.sh", "--healthcheck"]

ENTRYPOINT ["/usr/local/bin/pg_backup.sh"]
