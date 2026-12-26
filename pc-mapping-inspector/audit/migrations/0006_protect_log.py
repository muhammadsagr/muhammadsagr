"""السجل للإضافة فقط: القاعدة نفسها ترفض الحذف والتعديل، ولو أخطأ التطبيق.

المسموح تفريغ رابط المستخدم أو المشروع عند حذف صاحبه، والاسم المنسوخ يبقى.
مالك الجدول يستطيع تعطيل الـ trigger، فهذه حماية من الخطأ لا من مدير القاعدة.
"""

from django.db import migrations

CREATE = """
CREATE FUNCTION audit_log_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE'
        OR to_jsonb(NEW) - 'user_id' - 'project_id'
            IS DISTINCT FROM to_jsonb(OLD) - 'user_id' - 'project_id'
        OR (NEW.user_id IS NOT NULL AND NEW.user_id IS DISTINCT FROM OLD.user_id)
        OR (NEW.project_id IS NOT NULL AND NEW.project_id IS DISTINCT FROM OLD.project_id)
    THEN
        RAISE EXCEPTION 'audit log is append-only' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_auditlog
    FOR EACH ROW EXECUTE FUNCTION audit_log_append_only();
"""
REMOVE = """
DROP TRIGGER audit_log_append_only ON audit_auditlog;
DROP FUNCTION audit_log_append_only();
"""


class Migration(migrations.Migration):
    dependencies = [("audit", "0005_alter_auditlog_action")]
    operations = [migrations.RunSQL(CREATE, REMOVE)]
