-- Creates Resana Core's database and role in a shared Postgres (mounted into
-- /docker-entrypoint-initdb.d by Core's and the products' compose files).
CREATE ROLE core LOGIN PASSWORD 'core';
CREATE DATABASE core OWNER core;
