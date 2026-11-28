#!/bin/sh
# Runs once on first database initialisation: enables pgvector and creates the test database.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
  CREATE EXTENSION IF NOT EXISTS vector;
  CREATE DATABASE ${POSTGRES_DB}_test;
EOSQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "${POSTGRES_DB}_test" <<-EOSQL
  CREATE EXTENSION IF NOT EXISTS vector;
EOSQL
