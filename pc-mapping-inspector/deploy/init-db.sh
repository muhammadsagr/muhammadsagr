#!/bin/sh
# يعمل مرة واحدة عند إنشاء قاعدة جديدة. التطبيق يتصل بدور عادي لا يملك إلا قاعدته،
# ودور postgres بلا كلمة مرور، فلا يُستخدم إلا من داخل الحاوية.
set -eu
psql -v ON_ERROR_STOP=1 -v user="$APP_USER" -v password="$POSTGRES_PASSWORD" -v name="$APP_DB" <<'SQL'
CREATE ROLE :"user" LOGIN PASSWORD :'password';
CREATE DATABASE :"name" OWNER :"user";
REVOKE ALL ON DATABASE :"name" FROM PUBLIC;
ALTER ROLE postgres PASSWORD NULL;
SQL
