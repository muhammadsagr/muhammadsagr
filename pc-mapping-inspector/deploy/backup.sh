#!/usr/bin/env bash
# نسخة احتياطية من قاعدة البيانات والملفات المرفوعة، دون إيقاف الخدمة.
#   deploy/backup.sh [مجلد النسخ، والافتراضي backups]
set -euo pipefail
umask 077
root=$(cd "$(dirname "$0")/.." && pwd)
base=${1:-$root/backups}
mkdir -p "$base"
target=$(cd "$base" && pwd)/$(date +%Y%m%d-%H%M%S)
cd "$root"
mkdir "$target.partial"

# القاعدة أولاً: ملف يُرفع بعدها يبقى زائداً في النسخة، ولا ينقص ملف تذكره القاعدة.
docker compose exec -T db sh -c 'pg_dump -U postgres --format=custom "$APP_DB"' \
  > "$target.partial/db.dump"
docker compose exec -T db pg_restore --list < "$target.partial/db.dump" > /dev/null
# الرمز 1 من tar: ملف حُذف أثناء القراءة، وهذا متوقع.
docker compose exec -T web tar -C /data/uploads -cf - . > "$target.partial/uploads.tar" \
  || [ $? -eq 1 ]
tar -tf "$target.partial/uploads.tar" > /dev/null
(cd "$target.partial" && sha256sum db.dump uploads.tar > SHA256SUMS)

mv "$target.partial" "$target"  # الاسم النهائي لا يظهر إلا لنسخة مكتملة
echo "اكتملت النسخة: $target"
