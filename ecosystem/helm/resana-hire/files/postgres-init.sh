#!/bin/sh
# One PostgreSQL server for the local Resana Hire Stack, one database per product (never shared).
# Each product role owns its database without being a superuser, so FORCE ROW LEVEL SECURITY
# behaves exactly as on CloudNativePG in staging and production. Passwords are fictional dev values.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<'SQL'
CREATE ROLE platform LOGIN PASSWORD 'platform';
CREATE DATABASE platform OWNER platform;

CREATE ROLE keycloak LOGIN PASSWORD 'keycloak';
CREATE DATABASE keycloak OWNER keycloak;

CREATE ROLE litellm LOGIN PASSWORD 'litellm';
CREATE DATABASE litellm OWNER litellm;

CREATE ROLE kadr LOGIN PASSWORD 'kadr';
CREATE ROLE kadr_app LOGIN PASSWORD 'kadr_app' NOSUPERUSER NOBYPASSRLS;
CREATE ROLE kadr_reports LOGIN PASSWORD 'kadr_reports' NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE kadr OWNER kadr;
GRANT CONNECT ON DATABASE kadr TO kadr_app, kadr_reports;

CREATE ROLE pazira LOGIN PASSWORD 'pazira' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE pazira OWNER pazira;

CREATE ROLE moaref LOGIN PASSWORD 'moaref' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE moaref OWNER moaref;

CREATE ROLE fori LOGIN PASSWORD 'fori' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE fori OWNER fori;

CREATE ROLE resana_core LOGIN CREATEDB PASSWORD 'resana_core';
CREATE DATABASE resana_core OWNER resana_core;

CREATE ROLE ahanroba LOGIN PASSWORD 'ahanroba';
CREATE ROLE ahanroba_app LOGIN PASSWORD 'ahanroba_app' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
CREATE DATABASE ahanroba OWNER ahanroba;

CREATE ROLE niroo LOGIN PASSWORD 'niroo' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE niroo;
CREATE DATABASE identity;
GRANT CREATE ON DATABASE niroo TO niroo;
GRANT CREATE ON DATABASE identity TO niroo;
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname niroo -c 'CREATE SCHEMA niroo_api AUTHORIZATION niroo;'
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname identity -c 'CREATE SCHEMA niroo_identity AUTHORIZATION niroo;'
