#!/usr/bin/env bash
# استعادة نسخة من deploy/backup.sh. تتوقف الخدمة أثناءها.
#   deploy/restore.sh backups/20260101-020000
# القاعدة الحالية لا تُحذف: يُعاد تسميتها، ويطبع السكربت اسمها.
set -euo pipefail
source=$(cd "${1:?حدد مجلد النسخة}" && pwd)
cd "$(dirname "$0")/.."
(cd "$source" && sha256sum --check --quiet SHA256SUMS)

in_db() { docker compose exec -T db sh -euc "$1" sh "${@:2}"; }
stamp=$(date +%Y%m%d_%H%M%S)

docker compose up -d --wait db
docker compose stop web worker
trap 'echo "لم تكتمل الاستعادة. الخدمة متوقفة، وبيانات القاعدة السابقة باقية." >&2' ERR

in_db 'createdb -U postgres -O "$APP_USER" "${APP_DB}_new_$1"' "$stamp"
in_db 'pg_restore -U postgres --exit-on-error --single-transaction --no-owner --role="$APP_USER" \
  -d "${APP_DB}_new_$1"' "$stamp" < "$source/db.dump"
# الملفات تُضاف ولا يُحذف شيء. ما لا تذكره القاعدة تزيله الصيانة بعد يوم.
docker compose run --rm -T --no-deps --entrypoint tar web -C /data/uploads -xf - \
  < "$source/uploads.tar"
in_db 'psql -U postgres -v ON_ERROR_STOP=1 -q --single-transaction \
  -v db="$APP_DB" -v old="${APP_DB}_old_$1" -v new="${APP_DB}_new_$1" <<SQL
ALTER DATABASE :"db" RENAME TO :"old";
ALTER DATABASE :"new" RENAME TO :"db";
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
SQL' "$stamp"
trap - ERR
docker compose up -d --wait
echo "اكتملت الاستعادة. القاعدة السابقة محفوظة باسم ينتهي بـ _old_$stamp"
