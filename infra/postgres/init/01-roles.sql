-- Runs once, when the local data volume is first created.
-- Two roles (docs/06-security-privacy.md, decision 0003):
--   algoverify_owner  owns the schema and runs migrations.
--   algoverify_app    the application: privileges granted table by table, never DDL.
CREATE ROLE algoverify_owner LOGIN CREATEDB;
CREATE ROLE algoverify_app LOGIN;
ALTER DATABASE algoverify OWNER TO algoverify_owner;
